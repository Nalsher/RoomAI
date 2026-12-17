"""Opt-in live checks. Not selected by Django's default test discovery."""

import os
from unittest import skipUnless
from urllib.request import Request, build_opener

from django.test import SimpleTestCase

from apps.catalog.adapters.http import NoRedirects
from apps.catalog.contracts import SearchRequirements
from apps.catalog.factory import create_adapter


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
            request = Request(
                url, headers={"User-Agent": "RoomAI/0.1 (+https://github.com/Nalsher/RoomAI)"}
            )
            with build_opener(NoRedirects()).open(request, timeout=10) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers.get_content_maintype(), "image")
                signature = response.read(12)
                checks = {
                    "image/jpeg": signature.startswith(b"\xff\xd8\xff"),
                    "image/png": signature.startswith(b"\x89PNG\r\n\x1a\n"),
                    "image/webp": signature.startswith(b"RIFF") and signature[8:] == b"WEBP",
                    "image/avif": signature[4:] == b"ftypavif",
                }
                self.assertTrue(checks.get(response.headers.get_content_type()))
        print(f"{product.checked_at.isoformat()} {product.title} {product.price} RUB {product.url}")
