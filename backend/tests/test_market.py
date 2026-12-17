from decimal import Decimal
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from django.conf import settings
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from redis.exceptions import ConnectionError

from apps.catalog.adapters.http import CatalogHTTP, _local, _pause, _reserve
from apps.catalog.adapters.market import MarketCatalogAdapter, parse_listing
from apps.catalog.agent import FurnitureSearchAgent, _breaker, _key
from apps.catalog.contracts import SearchRequirements, SourceError
from apps.catalog.models import Product, ProductSource

LISTING = (Path(__file__).parent / "fixtures" / "market_beds.html").read_text()
BEDS = SearchRequirements("beds")
PUBLIC = {"adapter": "apps.catalog.adapters.market.MarketCatalogAdapter", "options": {}}
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


class MarketContractTests(SimpleTestCase):
    def test_selects_cart_price_without_bank_card_and_reads_by_id(self) -> None:
        adapter = MarketCatalogAdapter()
        with patch.object(adapter.http, "get", return_value=LISTING.encode()) as get:
            [item] = adapter.search(BEDS, "Москва")
            self.assertEqual(item.external_id, "beds:103558616479:93566776")
            self.assertEqual(item.price, Decimal("8964.00"))
            self.assertTrue(item.availability)
            self.assertTrue(item.images[0].startswith("https://avatars.mds.yandex.net/"))
            self.assertTrue(item.url.endswith("/103558616479"))
            self.assertEqual(adapter.get_product(item.external_id, "moscow").url, item.url)
            self.assertFalse(
                adapter.search(SearchRequirements("beds", max_price=Decimal(8874)), "moscow")
            )
            self.assertTrue(
                all(
                    c.args == ("https://market.yandex.ru/category/krovati",)
                    for c in get.call_args_list
                )
            )

    def test_rejects_foreign_region_or_malformed_id_before_network(self) -> None:
        adapter = MarketCatalogAdapter()
        with patch.object(adapter.http, "get") as get:
            with self.assertRaisesRegex(SourceError, "region_unsupported"):
                adapter.search(BEDS, "Санкт-Петербург")
            self.assertIsNone(adapter.get_product("../beds:1:2", "moscow"))
            get.assert_not_called()

    def test_incomplete_or_conflicting_offers_are_never_returned(self) -> None:
        for old, new in (
            ('"valueFmt": "8964"', '"valueFmt": "8874"'),
            ('"price": 8874', '"price": 8964'),
            ("withDiscount", "unknown"),
            ('"count": 106', '"count": 0'),
            ('"isError": false', '"isError": true'),
            ("<button ", "<button disabled "),
            ("avatars.mds.yandex.net", "example.org"),
            ("market.yandex.ru/card/", "example.org/card/"),
            ('"skuId": "103558616479"', '"skuId": ""'),
            ('"wareId": "', '"wareId": "mismatch'),
            ('"currency": "RUR"', '"currency": "USD"'),
        ):
            with self.subTest(field=old), self.assertRaisesRegex(SourceError, "invalid_offers"):
                parse_listing(LISTING.replace(old, new).encode(), "beds")

    def test_page_region_category_and_captcha(self) -> None:
        for data, code in (
            (LISTING.replace("Москва", "Санкт-Петербург"), "region_mismatch"),
            (LISTING.replace("213", "0"), "region_mismatch"),
            (LISTING.replace("Кровати", "Диваны"), "missing_listing"),
            ("<html>captcha</html>", "missing_listing"),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(SourceError, code):
                parse_listing(data.encode(), "beds")

    def test_explicit_zero_stock_excluded_in_search(self) -> None:
        empty = (
            LISTING.replace('"count": 106', '"count": 0')
            .replace('"quantityMaximum": "106"', '"quantityMaximum": "0"')
            .replace("<button ", "<button disabled ")
        )
        adapter = MarketCatalogAdapter()
        with patch.object(adapter.http, "get", return_value=empty.encode()):
            self.assertEqual(adapter.search(BEDS, "moscow"), [])
            [item] = adapter.search(SearchRequirements("beds", available_only=False), "moscow")
            self.assertFalse(item.availability)


@override_settings(CACHES=CACHES)
class RateLimitTests(SimpleTestCase):
    def setUp(self) -> None:
        cache.clear()
        _local.clear()
        self.addCleanup(_local.clear)

    def test_limit_is_shared_by_host_and_bounded(self) -> None:
        _reserve("market.yandex.ru")
        _reserve("www.divan.ru")
        with patch("time.sleep") as sleep, self.assertRaisesRegex(SourceError, "rate_limited"):
            _reserve("market.yandex.ru")
        sleep.assert_called_once_with(2)

    def test_explicit_restriction_stops_next_client_before_io(self) -> None:
        url = "https://market.yandex.ru/category/krovati"
        denied = HTTPError(url, 403, "", Message(), None)
        with patch.object(CatalogHTTP, "_read", side_effect=denied) as read:
            with self.assertRaisesRegex(SourceError, "http_403"):
                CatalogHTTP("market.yandex.ru").get(url)
            _local.clear()  # A separate worker sees the shared cooldown too.
            with self.assertRaisesRegex(SourceError, "rate_limited"):
                CatalogHTTP("market.yandex.ru").get(url)
            read.assert_called_once()

    def test_retry_after_and_outage(self) -> None:
        with patch.object(cache, "set", wraps=cache.set) as write:
            _pause("market.yandex.ru", "900")
            write.assert_called_once_with("catalog:http:market.yandex.ru", "paused", timeout=900)
        with patch("time.sleep") as sleep, self.assertRaisesRegex(SourceError, "rate_limited"):
            _reserve("market.yandex.ru")
        sleep.assert_not_called()
        with patch.object(cache, "add", side_effect=ConnectionError()), patch("time.sleep"):
            _reserve("www.divan.ru")
            with self.assertRaisesRegex(SourceError, "rate_limited"):
                _reserve("www.divan.ru")


@override_settings(
    CACHES=CACHES,
    FURNITURE_ENABLED_SOURCES={"yandex_market"},
    YANDEX_MARKET_MODE="public",
    FURNITURE_ADAPTERS={**settings.FURNITURE_ADAPTERS, "yandex_market": PUBLIC},
)
class MarketSyncTests(TestCase):
    def test_incremental_refresh_and_feed_cache_isolation(self) -> None:
        cache.clear()
        _breaker.cache_clear()
        self.addCleanup(_breaker.cache_clear)
        ProductSource.objects.filter(slug="yandex_market").update(is_active=True)
        agent = FurnitureSearchAgent()
        with patch.object(CatalogHTTP, "get", return_value=LISTING.encode()) as get:
            with self.captureOnCommitCallbacks(execute=True):
                first = agent.search(BEDS, "moscow")
            self.assertEqual(first.statuses["yandex_market"], "ok")
            row = Product.objects.get()
            self.assertEqual(agent.search(BEDS, "moscow").products, first.products)
            get.assert_called_once()
            with override_settings(YANDEX_MARKET_MODE="feed"):
                self.assertIsNone(cache.get(_key("yandex_market", "beds", "moscow")))
            with patch.object(Product.objects, "bulk_create") as write:
                second = agent.search(BEDS, "moscow", refresh=True)
                write.assert_not_called()
            self.assertEqual(second.statuses["yandex_market"], "ok")
            after = Product.objects.get()
            self.assertEqual(row.pk, after.pk)
            self.assertEqual(row.updated_at, after.updated_at)
            self.assertLess(row.checked_at, after.checked_at)
