"""Opt-in public category verification. Never navigate through a card challenge."""

import os
from unittest import skipUnless

from django.test import SimpleTestCase

from apps.catalog.adapters.market import MarketCatalogAdapter
from apps.catalog.contracts import SearchRequirements
from apps.catalog.factory import create_adapter
from tests.live_images import check_photo


@skipUnless(os.getenv("ROOMAI_LIVE_MARKET") == "1", "Requires external catalog access")
class MarketLiveTests(SimpleTestCase):
    def test_category_product_and_photo(self) -> None:
        adapter = create_adapter("yandex_market")
        self.assertIsInstance(adapter, MarketCatalogAdapter, "Set YANDEX_MARKET_MODE=public")
        products = adapter.search(SearchRequirements("beds"), "Москва")
        self.assertTrue(products)
        item = products[0]
        self.assertTrue(item.availability)
        self.assertTrue(item.url.startswith("https://market.yandex.ru/card/"))
        self.assertEqual(item.currency, "RUB")
        again = adapter.get_product(item.external_id, "moscow")
        self.assertIsNotNone(again)
        self.assertTrue(again.availability)
        self.assertEqual(again.url, item.url)
        self.assertEqual(again.price, item.price)
        check_photo(self, item.images[0])
        print(f"{item.checked_at.isoformat()} {item.title} {item.price} RUB {item.url}")
