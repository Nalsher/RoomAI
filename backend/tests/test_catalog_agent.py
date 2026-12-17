import json
from dataclasses import replace
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from redis.exceptions import ConnectionError

from apps.catalog.adapters.divan import DivanAdapter
from apps.catalog.adapters.feeds import HoffAdapter
from apps.catalog.adapters.http import CatalogHTTP
from apps.catalog.agent import FurnitureSearchAgent, _breaker
from apps.catalog.contracts import SearchRequirements, SourceError
from apps.catalog.models import Product, ProductSource
from apps.catalog.tasks import refresh_catalog
from tests.test_catalog_adapters import LISTING, MASSE, SOFAS


@override_settings(
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    FURNITURE_ENABLED_SOURCES={"divan"},
)
class SearchAgentTests(TestCase):
    def setUp(self) -> None:
        cache.clear()
        _breaker.cache_clear()
        self.addCleanup(_breaker.cache_clear)
        self.agent = FurnitureSearchAgent()
        ProductSource.objects.filter(slug="divan").update(is_active=True)
        self.http = patch.object(CatalogHTTP, "get", return_value=LISTING).start()
        self.addCleanup(patch.stopall)

    def test_seed_switch_and_cached_search_by_budget(self) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            result = self.agent.search(SOFAS, "Москва")
        self.assertEqual(len(result.products), 2)
        self.assertEqual(list(result.statuses.values()).count("disabled"), 4)
        self.assertEqual(result.statuses["divan"], "ok")
        cached = self.agent.search(
            SearchRequirements("sofas", query="Терракотовый", min_price=Decimal(64990)), "moscow"
        )
        self.assertEqual(cached.statuses["divan"], "cache")
        self.assertEqual([p.external_id for p in cached.products], [MASSE])
        self.assertFalse(
            self.agent.search(SearchRequirements("sofas", max_price=Decimal(1)), "moscow").products
        )
        ProductSource.objects.update(is_active=False)
        disabled = self.agent.search(SOFAS, "moscow")
        self.assertFalse(disabled.products)
        self.assertEqual(disabled.statuses["divan"], "disabled")
        self.http.assert_called_once()

    def test_upsert_and_loss_of_availability_with_different_regions(self) -> None:
        self.agent.search(SOFAS, "Москва")
        original = Product.objects.get(external_id=MASSE)
        self.http.return_value = (
            LISTING.decode()
            .replace("Москва", "Санкт-Петербург")
            .replace("/category/divany", "/sankt-peterburg/category/divany")
            .encode()
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.agent.search(SOFAS, "Санкт-Петербург")
        self.http.return_value = (
            LISTING.replace(b"64990", b"33992")
            .replace(b"64 990", b"33 992")
            .replace(b"InStock", b"OutOfStock")
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(refresh_catalog.run("divan", "sofas", "moscow"), "ok")
        original.refresh_from_db()
        self.assertFalse(original.is_available)
        self.assertEqual(original.price, Decimal("33992.00"))
        self.assertIsNotNone(original.source.last_sync_at)
        self.assertEqual(Product.objects.count(), 4)
        self.assertFalse(self.agent.search(SOFAS, "moscow").products)
        other = self.agent.search(SOFAS, "saint-petersburg")
        self.assertEqual(other.statuses["divan"], "cache")
        self.assertEqual(len(other.products), 2)
        self.assertEqual(other.products[-1].price, Decimal("64990.00"))
        self.assertEqual(self.http.call_count, 3)

    def test_inactive_feeds_are_skipped_and_missing_files_are_isolated(self) -> None:
        ProductSource.objects.update(is_active=True)
        feeds = set(settings.FURNITURE_ADAPTERS) - {"divan"}
        disabled = self.agent.search(SOFAS, "moscow", sources=tuple(feeds))
        self.assertEqual(disabled.statuses, dict.fromkeys(feeds, "disabled"))
        with TemporaryDirectory() as directory:
            adapters = dict(settings.FURNITURE_ADAPTERS)
            for slug in feeds:
                config = settings.FURNITURE_FEED_ADAPTERS[slug]
                adapters[slug] = {
                    **config,
                    "options": {**config["options"], "directory": Path(directory)},
                }
            with override_settings(
                FURNITURE_ADAPTERS=adapters, FURNITURE_ENABLED_SOURCES=set(adapters)
            ):
                result = self.agent.search(SOFAS, "moscow")
        self.assertEqual(
            result.statuses, {**dict.fromkeys(feeds, "feed_unavailable"), "divan": "ok"}
        )
        self.assertEqual(len(result.products), 2)
        self.assertEqual(set(Product.objects.values_list("source__slug", flat=True)), {"divan"})
        self.http.assert_called_once()

    def test_config_disables_cached_and_forced_search_even_when_db_is_active(self) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(self.agent.search(SOFAS, "moscow").products)
        with override_settings(FURNITURE_ENABLED_SOURCES=frozenset()):
            result = self.agent.search(SOFAS, "moscow", sources=("divan",))
            self.assertEqual(result.statuses, {"divan": "disabled"})
            self.assertFalse(result.products)
            self.assertEqual(refresh_catalog.run("divan", "sofas", "moscow"), "disabled")
        self.http.assert_called_once()

    @override_settings(FURNITURE_ENABLED_SOURCES={"divan", "hoff"})
    def test_parallelism_failure_isolation_and_sanitized_logs(self) -> None:
        ProductSource.objects.filter(slug="hoff").update(is_active=True)
        gate = Barrier(2, timeout=3)

        def fetch(url: str) -> bytes:
            gate.wait()
            return LISTING

        def fail(*args: object) -> None:
            gate.wait()
            raise RuntimeError("sensitive provider message")

        self.http.side_effect = fetch
        with (
            patch.object(HoffAdapter, "search", side_effect=fail),
            self.assertLogs("apps.catalog", level="INFO") as logs,
        ):
            result = self.agent.search(SOFAS, "moscow", sources=("hoff", "divan"))
        self.assertEqual(len(result.products), 2)
        self.assertEqual(result.statuses, {"divan": "ok", "hoff": "error:RuntimeError"})
        self.assertNotIn("sensitive", str(logs.output))
        self.assertEqual(
            {json.loads(r.getMessage())["source"] for r in logs.records}, {"divan", "hoff"}
        )

    def test_open_circuit_and_successful_recovery_probe(self) -> None:
        self.http.side_effect = SourceError("http_503")
        with patch("apps.catalog.agent.monotonic", return_value=10) as clock:
            for _ in range(3):
                self.assertEqual(self.agent.search(SOFAS, "moscow").statuses["divan"], "http_503")
            self.assertEqual(self.agent.search(SOFAS, "moscow").statuses["divan"], "circuit_open")
            self.assertEqual(self.http.call_count, 3)
            self.http.side_effect = None
            clock.return_value = 71
            self.assertEqual(self.agent.search(SOFAS, "moscow").statuses["divan"], "ok")
            self.assertEqual(self.http.call_count, 4)

    def test_wrong_partition_duplicate_or_older_batch_cannot_overwrite(self) -> None:
        older = DivanAdapter().search(SOFAS, "moscow")
        self.agent.search(SOFAS, "moscow")
        original = Product.objects.get(external_id=MASSE)
        for batch, code in (
            ([replace(older[0], source="hoff")], "invalid_partition"),
            ([older[0], older[0]], "duplicate_offer"),
            ([replace(older[0], price=Decimal("33992.00"))], "outdated_response"),
        ):
            with patch.object(DivanAdapter, "search", return_value=batch):
                result = self.agent.search(SOFAS, "moscow", refresh=True)
                self.assertEqual(result.statuses["divan"], code)
        original.refresh_from_db()
        self.assertEqual(original.price, Decimal("64990.00"))
        self.assertEqual(Product.objects.count(), 2)

    @override_settings(FURNITURE_DEEPLINKS={"divan": "https://partner.example/go?to={url}"})
    def test_affiliate_gate_applies_on_cache_hits(self) -> None:
        ProductSource.objects.filter(slug="divan").update(affiliate_enabled=True)
        with self.captureOnCommitCallbacks(execute=True):
            product = self.agent.search(SOFAS, "moscow").products[0]
        self.assertEqual(parse_qs(urlsplit(product.affiliate_url).query)["to"], [product.url])
        self.assertEqual(
            Product.objects.get(external_id=product.external_id).affiliate_url,
            product.affiliate_url,
        )
        ProductSource.objects.update(affiliate_enabled=False)
        second = self.agent.search(SOFAS, "moscow")
        self.assertEqual(second.statuses["divan"], "cache")
        self.assertIsNone(second.products[0].affiliate_url)

    def test_redis_fault_does_not_undo_postgres_write(self) -> None:
        with (
            patch.object(cache, "get", side_effect=ConnectionError),
            patch.object(cache, "set", side_effect=ConnectionError),
            self.captureOnCommitCallbacks(execute=True),
        ):
            result = self.agent.search(SOFAS, "moscow")
        self.assertEqual(result.statuses["divan"], "ok")
        self.assertEqual(Product.objects.count(), 2)

    def test_command_returns_json_and_signals_total_failure(self) -> None:
        output = StringIO()
        call_command(
            "search_furniture",
            "sofas",
            region="moscow",
            query="массе",
            source=["divan"],
            stdout=output,
        )
        data = json.loads(output.getvalue())
        self.assertEqual(data["products"][0]["price"], "64990.00")
        self.http.side_effect = SourceError("http_403")
        with self.assertRaises(CommandError):
            call_command(
                "search_furniture", "sofas", region="moscow", refresh=True, stdout=StringIO()
            )


@override_settings(FURNITURE_ENABLED_SOURCES={"divan"})
class RedisCatalogTests(TestCase):
    def test_real_cache_only_published_after_commit(self) -> None:
        # Keep test keys isolated even when the developer shares Redis with a running worker.
        backend = {**settings.CACHES["default"], "KEY_PREFIX": f"test-{uuid4()}"}
        ProductSource.objects.filter(slug="divan").update(is_active=True)
        agent = FurnitureSearchAgent()
        with (
            override_settings(CACHES={"default": backend}),
            patch.object(CatalogHTTP, "get", return_value=LISTING) as get,
        ):
            with self.captureOnCommitCallbacks(execute=True):
                first = agent.search(SOFAS, "moscow")
                self.assertIsNone(cache.get("catalog:v1:divan:moscow:sofas"))
            self.assertEqual(first.statuses["divan"], "ok")
            self.assertEqual(
                sorted(cache.get("catalog:v1:divan:moscow:sofas")),
                sorted(Product.objects.values_list("pk", flat=True)),
            )
            second = agent.search(SOFAS, "moscow")
            self.assertEqual(second.statuses["divan"], "cache")
            self.assertEqual(second.products, first.products)
            get.assert_called_once()
            cache.delete("catalog:v1:divan:moscow:sofas")
