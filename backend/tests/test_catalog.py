"""Offline batch contracts using a historical snapshot, never a production provider."""

import json
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from apps.catalog.contracts import Dimensions, ProductDTO, SearchRequirements
from apps.catalog.factory import REQUIRED_SOURCES, create_adapter, launch_blockers
from apps.catalog.models import ProductSource
from apps.catalog.tasks import search_catalog
from config import celery_app

SNAPSHOT = json.loads((Path(__file__).parent / "fixtures" / "catalog.json").read_text())
SOFA = ProductDTO(
    **{
        **SNAPSHOT,
        "images": tuple(SNAPSHOT["images"]),
        "dimensions": Dimensions(**SNAPSHOT["dimensions"]),
        "checked_at": datetime.fromisoformat(SNAPSHOT["checked_at"]),
    }
)
POSITION = {"id": "seat", "query": "Массе-М", "city": "Москва"}
BATCH = [POSITION, {**POSITION, "id": 2, "city": "Санкт-Петербург"}]


class FixtureAdapter:
    def search(self, requirements: SearchRequirements, region: str) -> list[ProductDTO]:
        if region == SOFA.region and requirements.query.casefold() in SOFA.title.casefold():
            return [SOFA]
        return []

    def get_product(self, external_id: str, region: str) -> ProductDTO | None:
        return SOFA if (external_id, region) == (SOFA.external_id, SOFA.region) else None


class UnreliableAdapter(FixtureAdapter):
    def search(self, requirements: SearchRequirements, region: str) -> list[ProductDTO]:
        if region == "Москва":
            raise TimeoutError
        raise RuntimeError("sensitive provider detail")


FIXTURE = "tests.test_catalog.FixtureAdapter"
ADAPTERS = {
    **settings.CATALOG_ADAPTERS,
    "divan": FIXTURE,
    "lemana": "tests.test_catalog.UnreliableAdapter",
}


class ContractTests(SimpleTestCase):
    def test_exact_kopecks_json_and_utc(self):
        self.assertEqual(json.loads(json.dumps(SOFA.to_dict())), SNAPSHOT)
        self.assertEqual(replace(SOFA, price_kopecks=1).price, Decimal("0.01"))
        local_time = datetime.fromisoformat("2026-12-17T15:26:52.917716+03:00")
        self.assertEqual(replace(SOFA, checked_at=local_time).to_dict(), SNAPSHOT)
        for changes in (
            {"price_kopecks": 12.5},
            {"price_kopecks": True},
            {"availability": 1},
            {"checked_at": local_time.replace(tzinfo=None)},
            {"url": "file:///local"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(SOFA, **changes)

    def test_explicit_unknowns_and_caps(self):
        missing = ProductDTO("divan", SOFA.external_id, SOFA.title, "Москва")
        data = missing.to_dict()
        for key in ("price_kopecks", "availability", "checked_at", "url", "images", "attributes"):
            self.assertIsNone(data[key])
        self.assertEqual(
            data["dimensions"], {"width_mm": None, "depth_mm": None, "height_mm": None}
        )
        self.assertTrue(SearchRequirements("диван").accepts(missing))
        self.assertFalse(SearchRequirements("диван").accepts(replace(SOFA, availability=False)))
        for key, limit in (
            ("max_price_kopecks", 6499000),
            ("max_width_mm", 2240),
            ("max_depth_mm", 1060),
            ("max_height_mm", 890),
        ):
            with self.subTest(key=key):
                exact = SearchRequirements("диван", **{key: limit})
                self.assertTrue(exact.accepts(SOFA))
                self.assertFalse(exact.accepts(missing))
                self.assertFalse(SearchRequirements("диван", **{key: limit - 1}).accepts(SOFA))

    def test_reject_invalid_batch_before_source_access(self):
        for positions in (
            [],
            BATCH + [POSITION],
            [{**POSITION, "id": "2"}, BATCH[1]],
            [{**POSITION, "max_price_kopecks": True}],
            [{**POSITION, "max_height_mm": -1}],
            [{**POSITION, "city": " "}],
            [{**POSITION, "query": ""}],
            [{**POSITION, "max_wdith_mm": 5}],
        ):
            with self.subTest(positions=positions), self.assertRaises(ValueError):
                search_catalog.run(positions)
        for invalid in ([], "divan", [""]):
            with self.assertRaises(ValueError):
                search_catalog.run(BATCH, invalid)

    def test_celery_routing_and_reply(self):
        route = celery_app.amqp.router.route
        self.assertEqual(route({}, search_catalog.name)["queue"].name, "catalog")
        self.assertEqual(route({}, "apps.other.tasks.example")["queue"].name, "roomai")
        self.assertTrue(celery_app.conf.task_ignore_result)
        self.assertFalse(search_catalog.ignore_result)
        self.assertEqual(celery_app.conf.result_backend, "rpc://")
        self.assertEqual(
            celery_app.amqp.queues["catalog"].queue_arguments["x-dead-letter-routing-key"],
            "catalog.dlq",
        )


class BatchTests(TestCase):
    def test_pending_and_disabled_adapters_never_report_success(self):
        self.assertEqual(
            set(settings.CATALOG_ADAPTERS),
            set(ProductSource.objects.values_list("slug", flat=True)),
        )
        self.assertEqual(set(REQUIRED_SOURCES), {"divan", "lemana", "wildberries", "yandex_market"})
        result = search_catalog.run(BATCH)
        self.assertEqual(result["candidates"], {"seat": [], "2": []})
        self.assertEqual(set(result["sources"]), set(REQUIRED_SOURCES) | {"hoff"})
        market = result["sources"].pop("yandex_market")
        self.assertEqual(market["status"], "disabled")
        for slug, report in result["sources"].items():
            self.assertEqual(
                report,
                {
                    "status": "not_implemented",
                    "positions": {"seat": "not_implemented", "2": "not_implemented"},
                },
            )
            with self.assertRaises(NotImplementedError):
                create_adapter(slug).get_product("unavailable", "Москва")
        expected = dict.fromkeys(REQUIRED_SOURCES, "not_implemented")
        expected["yandex_market"] = "disabled"
        self.assertEqual(launch_blockers(), expected)
        ProductSource.objects.filter(slug="yandex_market").update(is_active=True)
        self.assertEqual(launch_blockers()["yandex_market"], "unverified")
        with self.assertRaises(CommandError):
            call_command("check_catalog_launch")

    @override_settings(CATALOG_ADAPTERS=ADAPTERS)
    def test_celery_batch_isolates_failures_and_cities(self):
        ProductSource.objects.update(is_active=True)
        with self.assertLogs("apps.catalog.service", level="WARNING") as logs:
            result = search_catalog.apply(
                kwargs={
                    "positions": BATCH,
                    "sources": ["lemana", "divan", "hoff", "divan", "missing"],
                },
                throw=True,
            ).get()
        self.assertEqual(result["candidates"], {"seat": [SNAPSHOT], "2": []})
        self.assertEqual(
            result["sources"]["lemana"],
            {"status": "error", "positions": {"seat": "timeout", "2": "error"}},
        )
        self.assertEqual(result["sources"]["divan"]["status"], "ok")
        self.assertEqual(result["sources"]["hoff"]["status"], "not_implemented")
        self.assertEqual(result["sources"]["missing"]["status"], "unknown_source")
        self.assertNotIn("sensitive", str(logs.output) + json.dumps(result))
        self.assertNotIn("wildberries", result["sources"])
        self.assertEqual(create_adapter("divan").get_product(SOFA.external_id, "Москва"), SOFA)

    @override_settings(CATALOG_ADAPTERS=ADAPTERS)
    def test_disabled_then_budget_dimensions_and_query(self):
        self.assertEqual(
            search_catalog.run(BATCH, ["divan"])["sources"]["divan"]["status"], "disabled"
        )
        ProductSource.objects.filter(slug="divan").update(is_active=True)
        rows = [
            {**POSITION, "id": key, **params}
            for key, params in (
                ("exact", {"max_width_mm": 2240, "max_price_kopecks": 6499000}),
                ("price", {"max_price_kopecks": 6498999}),
                ("size", {"max_depth_mm": 1059}),
                ("text", {"query": "стол"}),
            )
        ]
        result = search_catalog.run(rows, ["divan"])
        self.assertEqual(
            result["candidates"], {"exact": [SNAPSHOT], "price": [], "size": [], "text": []}
        )
        self.assertEqual(result["sources"]["divan"]["status"], "ok")

    @override_settings(CATALOG_ADAPTERS={**ADAPTERS, "hoff": "missing.module.Provider"})
    def test_bad_adapter_load_and_wrong_partition_are_isolated(self):
        ProductSource.objects.update(is_active=True)
        with (
            patch.object(FixtureAdapter, "search", side_effect=[[SOFA], [SOFA]]),
            self.assertLogs("apps.catalog.service"),
        ):
            result = search_catalog.run(BATCH, ["hoff", "divan"])
        self.assertEqual(result["sources"]["hoff"]["status"], "error")
        self.assertEqual(result["sources"]["divan"]["status"], "partial")
        self.assertEqual(result["candidates"], {"seat": [SNAPSHOT], "2": []})

    @override_settings(CATALOG_ADAPTERS=dict.fromkeys(REQUIRED_SOURCES, FIXTURE))
    def test_launch_requires_every_verified_source_except_hoff(self):
        self.assertEqual(launch_blockers(), dict.fromkeys(REQUIRED_SOURCES, "disabled"))
        ProductSource.objects.filter(slug__in=REQUIRED_SOURCES).update(is_active=True)
        self.assertEqual(launch_blockers(), dict.fromkeys(REQUIRED_SOURCES, "unverified"))
        with override_settings(CATALOG_VERIFIED_SOURCES=frozenset(REQUIRED_SOURCES)):
            self.assertEqual(launch_blockers(), {})
            call_command("check_catalog_launch", stdout=StringIO())
            ProductSource.objects.filter(slug="wildberries").update(is_active=False)
            self.assertEqual(launch_blockers(), {"wildberries": "disabled"})
