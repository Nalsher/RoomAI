"""Opt-in live checks. Not selected by Django's default test discovery."""

import os
from unittest import skipUnless

from django.test import SimpleTestCase

from apps.catalog.contracts import SearchRequirements
from apps.catalog.factory import create_adapter
from tests.live_images import check_photo


@skipUnless(os.getenv("ROOMAI_LIVE_DIVAN") == "1", "Requires external catalog access")
class DivanLiveTests(SimpleTestCase):
    def test_listing_detail_and_photo(self) -> None:
        adapter = create_adapter("divan")
        results = adapter.search(SearchRequirements("sofas"), "moscow")
        self.assertTrue(results)
        candidate = results[0]
        self.assertTrue(candidate.availability)
        product = adapter.get_product(candidate.external_id, candidate.region)
        self.assertIsNotNone(product)
        self.assertEqual(product.price, candidate.price)
        self.assertEqual(product.currency, "RUB")
        self.assertEqual(product.url, candidate.url)
        self.assertTrue(product.availability)
        for url in {candidate.images[0], product.images[0]}:
            check_photo(self, url)
        print(f"{product.checked_at.isoformat()} {product.title} {product.price} RUB {product.url}")
