"""Opt-in integration test. Isolate fixture messages from all regular workers."""

from unittest.mock import patch
from uuid import uuid4

from celery.contrib.testing.worker import start_worker
from django.test import TransactionTestCase, override_settings
from kombu import Queue

from apps.catalog.models import ProductSource
from apps.catalog.tasks import read_market_card, search_catalog
from config import celery_app
from tests.test_catalog import ADAPTERS, BATCH, SNAPSHOT
from tests.test_yandex_market import MARKET, PAGE, READER, SEAT


@override_settings(CATALOG_ADAPTERS=ADAPTERS)
class BrokerTests(TransactionTestCase):
    def test_batch_rpc(self) -> None:
        ProductSource.objects.filter(slug__in=["divan", "lemana", MARKET]).update(is_active=True)
        name = f"catalog-test-{uuid4().hex}"
        queue = Queue(name, routing_key=name, durable=True, auto_delete=True)
        celery_app.amqp.queues.add(queue)
        with start_worker(
            celery_app,
            queues=[name],
            perform_ping_check=False,
            pool="solo",
            use_eventloop=False,
            shutdown_timeout=20,
        ):
            job = search_catalog.apply_async(
                kwargs={"positions": BATCH, "sources": ["divan", "lemana", "hoff"]},
                queue=name,
            )
            response = job.get(timeout=15)
            with patch(READER, return_value=PAGE):
                market = search_catalog.apply_async(args=([SEAT], [MARKET]), queue=name).get(
                    timeout=15
                )
                (item,) = market["candidates"]["seat"]
                card = read_market_card.apply_async(
                    args=(item["url"], item["region"]), queue=name
                ).get(timeout=15)
        self.assertEqual(card["status"], "ok")
        self.assertEqual(card["product"]["variant_id"], item["variant_id"])
        self.assertEqual(card["product"]["price_type"], "pay")
        self.assertEqual(card["product"]["price_kopecks"], 3025500)
        self.assertIsNone(card["product"]["price_regular"])
        self.assertEqual(response["candidates"], {"seat": [SNAPSHOT], "2": []})
        self.assertEqual(response["sources"]["divan"]["status"], "ok")
        self.assertEqual(
            response["sources"]["lemana"]["positions"], {"seat": "timeout", "2": "error"}
        )
        self.assertEqual(response["sources"]["hoff"]["status"], "not_implemented")
