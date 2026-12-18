"""Offline DOM tests, run explicitly on the catalog image with Playwright."""

import json
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase
from playwright.sync_api import Page

from apps.catalog.adapters.yandex_market import YandexMarketAdapter
from apps.catalog.contracts import SearchRequirements, SourceAccessError

SEARCH = (Path(__file__).parent / "fixtures" / "market_search.html").read_text()


class BrowserTests(SimpleTestCase):
    def setUp(self):
        self.html = SEARCH
        self.status = 200
        self.adapter = YandexMarketAdapter()
        goto = Page.goto

        def offline(page, url, **kwargs):
            def intercept(route):
                if route.request.resource_type == "document":
                    route.fulfill(
                        status=self.status, content_type="text/html; charset=utf-8", body=self.html
                    )
                else:
                    route.abort()

            page.route("**/*", intercept)
            return goto(page, url, **kwargs)

        self.enterContext(patch.object(Page, "goto", offline))

    def test_saved_snippet_and_synthetic_jsonld_round_trip(self):
        (item,) = self.adapter.search(SearchRequirements("кровать"), "Москва")
        self.assertEqual(item.price_pay, 887400)
        self.assertIsNone(item.price_regular)
        self.assertTrue(item.images)
        self.assertTrue(item.availability)
        self.assertEqual(item.sku, "103558616479")
        self.assertEqual(item.offer_id, "sd6-L0S2yyd3nOwnmzRnxQ")
        self.assertIn("do-waremd5=", item.url)
        self.assertIsNone(item.delivery_confirmed)
        self.assertTrue(item.delivery_cost_requires_address)

        # Synthetic card markup. No saved live card exists for this listing.
        graph = {
            "@graph": [
                {
                    "@type": "Product",
                    "name": item.title,
                    "sku": item.sku,
                    "image": item.images,
                    "offers": {
                        "@type": "Offer",
                        "price": "8874",
                        "priceCurrency": "RUB",
                        "availability": "https://schema.org/InStock",
                    },
                }
            ]
        }
        self.html = f"""<div data-zone-name="deliveryPoint">Москва • Укажите адрес</div>
            <script type="application/ld+json">{json.dumps(graph)}</script>
            <div data-auto="mainPrice"><s>55 566 ₽</s></div>"""
        card = self.adapter.get_product(item.url, "Москва")
        self.assertIsNone(card.price_kopecks)
        self.assertIsNone(card.price_regular)
        self.assertEqual(card.price_reference, 5556600)
        self.assertEqual(card.url, item.url)
        self.assertTrue(card.availability)
        self.html = self.html.replace("<s>", "Цена с картой Яндекс Пэй 30 255 ₽ <s>")
        card = self.adapter.get_product(item.url, "Москва")
        self.assertEqual(card.price_pay, 3025500)
        self.assertIsNone(card.price_regular)

    def test_challenge_even_on_http_success(self):
        self.html = "<title>Я не робот</title>"
        with self.assertRaisesRegex(SourceAccessError, "captcha"):
            self.adapter.search(SearchRequirements("диван"), "Барнаул")
