"""Offline contract cases. Amounts from the pilot are not a live Barnaul card."""

from dataclasses import replace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings

from apps.catalog.adapters.market.browser import ORIGIN, check_access
from apps.catalog.adapters.yandex_market import YandexMarketAdapter, prices
from apps.catalog.contracts import ProductDTO, SearchRequirements, SourceAccessError
from apps.catalog.estimate import estimate_products
from apps.catalog.models import ProductSource
from apps.catalog.tasks import read_market_card, search_catalog
from config import celery_app
from tests.test_catalog import ADAPTERS, POSITION, SNAPSHOT

READER = "apps.catalog.adapters.yandex_market.read_page"
# Constructed variant and card markup for contract tests, no live item claim.
URL = ORIGIN + "/card/fixture/123?sku=10&offerId=22&variantId=33&ogV=424"
PILOT = {"text": "Цена с картой Яндекс Пэй 30\u202f255 ₽", "crossed": ["55 566 ₽"]}
ROW = {"title": "Тестовый фрагмент", "url": URL, "prices": PILOT}
PAGE = {"city": "Барнаул", "needsAddress": True, "rows": [ROW]}
MARKET = "yandex_market"
SEAT = {"id": "seat", "city": "Барнаул", "query": "диван"}


class PriceTests(SimpleTestCase):
    def test_pay_budget_and_unknown_delivery(self):
        with patch(READER, return_value=PAGE) as read:
            adapter = YandexMarketAdapter()
            (item,) = adapter.search(
                SearchRequirements("диван", max_price_kopecks=3025500), "Барнаул"
            )
            self.assertIn("lr=197", read.call_args.args[0])
            self.assertEqual(
                adapter.search(SearchRequirements("диван", max_price_kopecks=3025499), "Барнаул"),
                [],
            )
        self.assertEqual(item.price_kopecks, 3025500)
        self.assertEqual(item.price_type, "pay")
        self.assertEqual(item.price_pay, 3025500)
        self.assertIsNone(item.price_regular)
        self.assertEqual(item.price_reference, 5556600)
        self.assertEqual(item.delivery_context, "Барнаул")
        self.assertTrue(item.delivery_cost_requires_address)
        self.assertTrue(item.delivery_eta_requires_address)
        self.assertIsNone(item.delivery_confirmed)
        self.assertIsNone(item.delivery_cost_kopecks)
        self.assertIsNone(item.delivery_eta)
        self.assertEqual(item, ProductDTO.from_dict(item.to_dict()))
        quote = estimate_products([(item, 2)])
        self.assertEqual(quote["label"], "Итого с Яндекс Пэй")
        self.assertEqual(quote["total_kopecks"], 6051000)
        for key in ("total_without_pay_kopecks", "total_with_delivery_kopecks", "delivery_kopecks"):
            self.assertIsNone(quote[key])

    def test_both_prices_only_with_explicit_evidence(self):
        data = prices({"text": "Цена с Яндекс Пэй 100,55 ₽ Обычная цена 110 ₽"})
        both = ProductDTO(MARKET, "fixture", "Тест", "Барнаул", **data)
        self.assertEqual(both.price_regular, 11000)
        self.assertEqual(both.price_pay, 10055)
        self.assertEqual(both.price_type, "pay")
        regular = replace(both, price_kopecks=11000, price_type="regular", price_pay=None)
        quote = estimate_products([(regular, 1), (both, 2)])
        self.assertEqual(quote["total_without_pay_kopecks"], 33000)
        self.assertEqual(quote["total_kopecks"], 31110)
        self.assertEqual(quote["label"], "Итого с Яндекс Пэй")
        self.assertEqual(prices({"text": "100 ₽ с Яндекс Пэй"})["price_pay"], 10000)
        self.assertIsNone(prices({"text": "с Яндекс Пэй 100 ₽", "bank": ["101"]})["price_pay"])
        with self.assertRaises(ValueError):
            replace(both, price_type="regular")
        with self.assertRaises(ValueError):
            replace(both, price_type=None)

    def test_unknown_price_or_reference_alone_cannot_fit_cap(self):
        raw = prices({"text": "Цена 30 255 ₽", "price": 30255, "crossed": ["55 566 ₽"]})
        item = ProductDTO(MARKET, "fixture", "Тест", "Барнаул", **raw)
        self.assertIsNone(item.price_regular)
        self.assertIsNone(item.price_kopecks)
        self.assertIsNone(item.price_type)
        self.assertFalse(SearchRequirements("диван", max_price_kopecks=5556600).accepts(item))
        with patch(READER, return_value=PAGE):
            pay = YandexMarketAdapter().get_product(URL, "Барнаул")
        quote = estimate_products([(pay, 1), (item, 1)])
        self.assertIsNone(quote["total_kopecks"])
        self.assertIsNone(quote["total_without_pay_kopecks"])
        self.assertEqual(quote["label"], "Итого с Яндекс Пэй")

    def test_direct_link_and_id_resolution(self):
        with patch(
            READER, return_value={**PAGE, "rows": [{**ROW, "url": URL + "&cpc=tracking"}]}
        ) as read:
            item = YandexMarketAdapter().get_product("123", "Барнаул")
        self.assertEqual(item.url, URL)
        self.assertEqual(read.call_args.args[0], URL + "&lr=197")
        self.assertEqual(
            (item.external_id, item.sku, item.offer_id, item.variant_id), ("123", "10", "22", "33")
        )
        with (
            patch(READER, return_value={**PAGE, "rows": [{**ROW, "sku": "11"}]}),
            self.assertRaises(ValueError),
        ):
            YandexMarketAdapter().get_product(URL, "Барнаул")
        # A redirect may add a selector. Keep it, but never accept a changed one.
        with patch(READER, return_value=PAGE):
            card = YandexMarketAdapter().get_product(URL.split("?")[0], "Барнаул")
            self.assertEqual(card.url, URL)
            with self.assertRaises(ValueError):
                YandexMarketAdapter().get_product(
                    URL.replace("variantId=33", "variantId=34"), "Барнаул"
                )
        for value in (
            URL.replace("https:", "http:"),
            URL.replace(".ru/", ".ru@evil.test/"),
            ORIGIN + "/auth",
            ORIGIN + "/card/test/12/../auth",
        ):
            with self.subTest(value=value), patch(READER) as read, self.assertRaises(ValueError):
                YandexMarketAdapter().get_product(value, "Барнаул")
            read.assert_not_called()

    def test_challenges(self):
        for url, title, status, reason in (
            (ORIGIN + "/showcaptcha", "", 200, "captcha"),
            (ORIGIN, "Я не робот", 403, "captcha"),
            (ORIGIN, "", 403, "access_denied"),
            (ORIGIN, "", 429, "access_denied"),
            (ORIGIN + "/auth", "", 200, "access_denied"),
        ):
            with (
                self.subTest(url=url, status=status),
                self.assertRaisesRegex(SourceAccessError, reason),
            ):
                check_access(url, title, status)


class MarketBatchTests(TestCase):
    @override_settings(CATALOG_ADAPTERS=ADAPTERS)
    def test_partial_results_and_other_source_survive(self):
        ProductSource.objects.filter(slug__in=[MARKET, "divan"]).update(is_active=True)
        for reason in ("captcha", "access_denied"):
            with patch(READER, side_effect=[PAGE, SourceAccessError(reason)]) as read:
                result = search_catalog.run(
                    [SEAT, {**SEAT, "id": 2}, {**POSITION, "id": 3}], [MARKET, "divan"]
                )
            self.assertEqual(read.call_count, 2)
            self.assertEqual(
                result["sources"][MARKET],
                {"status": reason, "positions": {"seat": "ok", "2": reason, "3": "skipped"}},
            )
            self.assertEqual(result["candidates"]["seat"][0]["price_type"], "pay")
            self.assertEqual(result["candidates"]["3"], [SNAPSHOT])

    def test_region_mismatch_does_not_import_another_city_price(self):
        ProductSource.objects.filter(slug=MARKET).update(is_active=True)
        for actual in ("Москва", ""):
            with patch(READER, return_value={**PAGE, "city": actual}):
                result = search_catalog.run([SEAT], [MARKET])
            self.assertEqual(result["sources"][MARKET]["status"], "region_mismatch")
            self.assertEqual(result["candidates"]["seat"], [])

    def test_selected_card_task_gate_route_and_status(self):
        self.assertEqual(
            celery_app.amqp.router.route({}, read_market_card.name)["queue"].name, "catalog"
        )
        with patch(READER) as read:
            self.assertEqual(read_market_card.run(URL, "Барнаул")["status"], "disabled")
            read.assert_not_called()
        ProductSource.objects.filter(slug=MARKET).update(is_active=True)
        with patch(READER, side_effect=[PAGE, SourceAccessError("captcha")]):
            card = read_market_card.run(URL, "Барнаул")
            self.assertEqual(card["product"]["price_kopecks"], 3025500)
            self.assertEqual(
                read_market_card.run(URL, "Барнаул"), {"status": "captcha", "product": None}
            )
