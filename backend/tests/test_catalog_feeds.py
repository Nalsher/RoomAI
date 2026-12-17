"""Offline YML contracts. No merchant API, network, or database access."""

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from lxml import etree

from apps.catalog.adapters.feeds import FeedAdapter
from apps.catalog.contracts import Dimensions, SearchRequirements, SourceError
from apps.catalog.factory import create_adapter

FIXTURE = (Path(__file__).parent / "fixtures" / "divan_offer.xml").read_text()
SOFAS = SearchRequirements("sofas", query="Массе-М")


@override_settings(FURNITURE_ADAPTERS=settings.FURNITURE_FEED_ADAPTERS)
class FeedContractTests(SimpleTestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        clock = patch("apps.catalog.adapters.feeds.timezone.now")
        clock.start().return_value = datetime.fromisoformat("2026-12-17T12:00:00+00:00")
        self.addCleanup(clock.stop)

    def prepare(self, slug: str) -> tuple[FeedAdapter, Path]:
        adapter = create_adapter(slug)
        self.assertIsInstance(adapter, FeedAdapter)
        adapter.directory = self.directory
        adapter.image_hosts = adapter.hosts  # Ignore any locally configured partner CDNs.
        path = self.directory / slug / "moscow.xml"
        path.parent.mkdir()
        path.write_text(FIXTURE)
        return adapter, path

    def check_contract(self, slug: str, host: str) -> None:
        adapter, path = self.prepare(slug)
        self.assertIn(host, adapter.hosts)
        with self.assertRaisesRegex(SourceError, "feed_unavailable"):
            adapter.search(SOFAS, "saint-petersburg")
        # A foreign product must never be accepted under production domain settings.
        with self.assertRaisesRegex(SourceError, "invalid_offers"):
            adapter.search(SOFAS, "moscow")
        adapter.hosts = ("www.divan.ru",)
        with self.assertRaisesRegex(SourceError, "invalid_offers"):
            adapter.search(SOFAS, "moscow")
        # Allow the captured item's two hosts only on this isolated test instance.
        adapter.image_hosts = ("cdn.servicecdn.ru",)
        [product] = adapter.search(SOFAS, "Москва")
        self.assertEqual((product.source, product.region), (slug, "moscow"))
        self.assertEqual(product.external_id, "367511")
        self.assertEqual(product.dimensions, Dimensions(2240, 1060, 890))
        self.assertEqual(product.price, Decimal("64990.00"))
        self.assertEqual(product.attributes["Цвет"], "Терракотовый")
        self.assertEqual(len(product.images), 2)
        self.assertEqual(adapter.get_product(product.external_id, "moscow"), product)
        self.assertIsNone(adapter.get_product("missing", "moscow"))
        self.assertFalse(adapter.search(SearchRequirements("tables"), "moscow"))
        path.write_text(FIXTURE.replace('available="true"', 'available="false"'))
        self.assertEqual(adapter.search(SOFAS, "moscow"), [])
        self.assertFalse(adapter.get_product("367511", "moscow").availability)

    def test_hoff(self) -> None:
        self.check_contract("hoff", "hoff.ru")

    def test_lemana(self) -> None:
        self.check_contract("lemana", "lemanapro.ru")

    def test_wildberries(self) -> None:
        self.check_contract("wildberries", "www.wildberries.ru")

    def test_yandex_market(self) -> None:
        self.check_contract("yandex_market", "market.yandex.ru")

    def test_vendor_model_and_duplicate_sku(self) -> None:
        adapter, path = self.prepare("hoff")
        adapter.hosts = ("www.divan.ru",)
        adapter.image_hosts = ("cdn.servicecdn.ru",)
        root = etree.fromstring(FIXTURE.encode())
        offers = root.find("shop/offers")
        item = offers.find("offer")
        item.set("type", "vendor.model")
        item.remove(item.find("name"))
        etree.SubElement(item, "typePrefix").text = "Диван прямой"
        etree.SubElement(item, "vendor").text = "divan.ru"
        path.write_bytes(etree.tostring(root))
        with self.assertRaisesRegex(SourceError, "invalid_offers"):
            adapter.search(SOFAS, "moscow")
        etree.SubElement(item, "model").text = "Массе-М Велюр Терракотовый"
        path.write_bytes(etree.tostring(root))
        [product] = adapter.search(SOFAS, "moscow")
        self.assertEqual(product.title, "Диван прямой divan.ru Массе-М Велюр Терракотовый")
        offers.append(etree.fromstring(etree.tostring(item)))
        path.write_bytes(etree.tostring(root))
        with self.assertRaisesRegex(SourceError, "duplicate_offer"):
            adapter.search(SOFAS, "moscow")

    def test_unsafe_stale_and_wrong_region_feeds_fail_closed(self) -> None:
        adapter, path = self.prepare("hoff")
        adapter.hosts = ("www.divan.ru",)
        adapter.image_hosts = ("cdn.servicecdn.ru",)
        for value, code in (
            ("<incomplete", "invalid_feed"),
            (
                '<!DOCTYPE yml_catalog [<!ENTITY x SYSTEM "file:///etc/hosts">]>' + FIXTURE,
                "invalid_feed",
            ),
            (FIXTURE.replace("Москва", "Санкт-Петербург"), "region_mismatch"),
            (FIXTURE.replace("2026-12-17", "2026-12-16"), "feed_expired"),
            (FIXTURE.replace("2026-12-17", "2026-12-18"), "feed_expired"),
            (FIXTURE.replace('available="true"', ""), "invalid_offers"),
            (FIXTURE.replace("<offer ", '<offer region="Санкт-Петербург" '), "invalid_offers"),
        ):
            with self.subTest(code=code), self.assertRaisesRegex(SourceError, code):
                path.write_text(value)
                adapter.search(SOFAS, "moscow")
