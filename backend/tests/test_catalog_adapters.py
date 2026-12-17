from decimal import Decimal
from email.message import Message
from pathlib import Path
from unittest.mock import MagicMock, call, patch
from urllib.error import HTTPError

from django.test import SimpleTestCase

from apps.catalog.adapters.divan import DivanAdapter
from apps.catalog.adapters.http import CatalogHTTP, NoRedirects
from apps.catalog.adapters.normalize import deeplink, https_url, millimetres, money
from apps.catalog.contracts import Dimensions, SearchRequirements, SourceError
from apps.catalog.factory import create_adapter

FIXTURES = Path(__file__).parent / "fixtures"
LISTING = (FIXTURES / "divan_sofas.html").read_bytes()
DETAIL = (FIXTURES / "divan_first.html").read_bytes()
MASSE = "divan-pryamoj-masse-m-velyur-terrakotovyj"
SOFAS = SearchRequirements("sofas")


class NormalizationTests(SimpleTestCase):
    def test_exact_amounts_and_units(self) -> None:
        for text in ("64 990", "64\u202f990,00", "64990.00"):
            self.assertEqual(money(text), Decimal("64990.00"))
        for invalid in ("64 99", "1.005", "-1", "inf", "NaN", "1e9", "64-990"):
            with self.assertRaises(ValueError):
                money(invalid)
        self.assertEqual(millimetres("2,24", "м"), 2240)
        self.assertEqual(millimetres("106 см", ""), 1060)
        self.assertEqual(millimetres("890", "мм"), 890)
        self.assertIsNone(millimetres("80–100", "см"))
        self.assertIsNone(millimetres("224", ""))

    def test_no_untrusted_hosts_or_userinfo(self) -> None:
        for url in (
            "https://127.0.0.1/x",
            "https://www.divan.ru@evil.example/x",
            "https://www.divan.ru.evil.example/x",
            "file:///etc/hosts",
            "http://www.divan.ru/x",
            "https://www.divan.ru:443/x",
        ):
            with self.assertRaises(ValueError):
                https_url(url, ("www.divan.ru",))
        with self.assertRaises(SourceError):
            deeplink("javascript:{url}", "https://www.divan.ru/")

    def test_invalid_queries(self) -> None:
        with self.assertRaises(ValueError):
            SearchRequirements("sofas", min_price=Decimal(3), max_price=Decimal(1))
        with self.assertRaises(ValueError):
            SearchRequirements("unknown")
        with self.assertRaises(ValueError):
            DivanAdapter(pages=4)


class DivanContractTests(SimpleTestCase):
    def test_search_and_detail_match_correct_variant(self) -> None:
        adapter = create_adapter("divan")
        requirements = SearchRequirements("sofas", query="МАССЕ терракот", max_price=Decimal(64990))
        with patch.object(CatalogHTTP, "get", side_effect=[LISTING, DETAIL]) as get:
            [product] = adapter.search(requirements, "Москва")
            detail = adapter.get_product(product.external_id, "moscow")
        self.assertEqual(product.external_id, MASSE)
        self.assertEqual(product.price, Decimal("64990.00"))
        self.assertEqual(product.dimensions, Dimensions(2240, 1060, 890))
        self.assertEqual(product.attributes["Механизм трансформации"], "пантограф")
        self.assertEqual(product.url, "https://www.divan.ru/product/" + MASSE)
        self.assertTrue(product.images[0].startswith("https://cdn.servicecdn.ru/"))
        self.assertTrue(product.availability)
        self.assertEqual(detail.url, product.url)
        self.assertEqual(detail.attributes["sku"], "367511")
        self.assertEqual(detail.price, product.price)
        self.assertEqual(detail.dimensions, product.dimensions)
        self.assertEqual(len(detail.images), 2)
        self.assertEqual(
            get.call_args_list, [call("https://www.divan.ru/category/divany"), call(product.url)]
        )

    def test_standalone_product_requires_matching_offer_and_product_id(self) -> None:
        slug = "jurnalnyj-stol-hejko-1-bordo"
        page = (FIXTURES / "divan_tables.html").read_bytes()
        with patch.object(CatalogHTTP, "get", return_value=page):
            table = DivanAdapter().get_product(slug, "moscow")
            self.assertEqual(table.category, "tables")
            self.assertEqual(table.price, Decimal("21990.00"))
            self.assertEqual(table.dimensions, Dimensions(670, 750, 250))
            with self.assertRaisesRegex(SourceError, "missing_product"):
                DivanAdapter().get_product(MASSE, "moscow")
        with (
            patch.object(CatalogHTTP, "get", return_value=page.replace(b"#product", b"#other")),
            self.assertRaisesRegex(SourceError, "missing_product"),
        ):
            DivanAdapter().get_product(slug, "moscow")

    def test_bed_footprint_can_lack_height(self) -> None:
        page = (FIXTURES / "divan_beds.html").read_bytes()
        with patch.object(CatalogHTTP, "get", return_value=page):
            bed = DivanAdapter().get_product("krovat-kalvi-160-velyur-bejevyj", "moscow")
        self.assertEqual(bed.dimensions, Dimensions(1810, 2170, None))

    def test_wrong_region_and_untrusted_path_are_rejected(self) -> None:
        with patch.object(CatalogHTTP, "get", return_value=LISTING) as get:
            with self.assertRaisesRegex(SourceError, "region_mismatch"):
                DivanAdapter().search(SOFAS, "Санкт-Петербург")
            with self.assertRaises(ValueError):
                DivanAdapter().get_product("../other", "moscow")
            with self.assertRaises(ValueError):
                DivanAdapter().search(SOFAS, "unknown")
            get.assert_called_once_with("https://www.divan.ru/sankt-peterburg/category/divany")

    def test_region_specific_offer_overrides_default_detail(self) -> None:
        spb = (
            LISTING.decode()
            .replace("Москва", "Санкт-Петербург")
            .replace("/category/divany", "/sankt-peterburg/category/divany")
            .replace("InStock", "OutOfStock")
        )
        with patch.object(CatalogHTTP, "get", side_effect=[DETAIL, spb.encode()]):
            product = DivanAdapter().get_product(MASSE, "saint-petersburg")
        self.assertFalse(product.availability)
        self.assertEqual(product.region, "saint-petersburg")

    def test_skip_conflicting_price_and_do_not_guess_ambiguous_size(self) -> None:
        with patch.object(CatalogHTTP, "get", return_value=LISTING.replace(b"64 990", b"33 992")):
            [product] = DivanAdapter().search(SOFAS, "moscow")
        self.assertIn("Олви", product.title)
        self.assertEqual(product.dimensions, Dimensions())

    def test_missing_data_does_not_appear_as_zero_matches(self) -> None:
        for bad in (
            LISTING.replace(b"ItemList", b"Organization"),
            LISTING.replace(b"RUB", b"USD"),
            LISTING.replace(b"InStock", b"Unknown"),
            LISTING.replace(b"cdn.servicecdn.ru", b"evil.example"),
        ):
            with patch.object(CatalogHTTP, "get", return_value=bad), self.assertRaises(SourceError):
                DivanAdapter().search(SOFAS, "moscow")

    def test_pagination_requires_published_link_and_deduplicates(self) -> None:
        page2 = LISTING.replace(b"divany#itemlist", b"divany/page-2#itemlist")
        with patch.object(CatalogHTTP, "get", side_effect=[LISTING, page2]) as get:
            products = DivanAdapter(pages=3).search(SOFAS, "moscow")
        self.assertEqual(len(products), 2)
        self.assertEqual(get.call_count, 2)


class HttpTests(SimpleTestCase):
    def setUp(self) -> None:
        for name in ("_reserve", "_pause"):
            limiter = patch(f"apps.catalog.adapters.http.{name}")
            limiter.start()
            self.addCleanup(limiter.stop)
        self.http = CatalogHTTP("www.divan.ru", timeout=2)
        self.url = "https://www.divan.ru/category/divany"

    def test_timeout_and_transient_errors_have_bounded_backoff(self) -> None:
        unavailable = HTTPError(self.url, 503, "", Message(), None)
        with (
            patch.object(self.http, "_read", side_effect=[TimeoutError(), unavailable, LISTING]),
            patch("time.sleep") as sleep,
        ):
            self.assertEqual(self.http.get(self.url), LISTING)
        self.assertEqual(sleep.call_args_list, [call(0.25), call(0.5)])
        with (
            patch.object(self.http, "_read", side_effect=TimeoutError()) as read,
            patch("time.sleep"),
            self.assertRaisesRegex(SourceError, "network_error"),
        ):
            self.http.get(self.url)
        self.assertEqual(read.call_count, 3)

    def test_no_challenge_retry_or_redirect(self) -> None:
        self.assertIsNone(NoRedirects().redirect_request())
        for status in (302, 401, 403, 429, 498, 503):
            headers = Message()
            if status == 503:
                headers["Retry-After"] = "120"
            error = HTTPError(self.url, status, "", headers, None)
            with (
                patch.object(self.http, "_read", side_effect=error) as read,
                self.assertRaisesRegex(SourceError, f"http_{status}"),
            ):
                self.http.get(self.url)
            read.assert_called_once()

    def test_timeout_forwarded_and_page_size_bounded(self) -> None:
        response = MagicMock(status=200)
        response.headers.get_content_type.return_value = "text/html"
        response.read1.side_effect = [LISTING, b""]
        with (
            patch.object(self.http.opener, "open") as opener,
            patch("apps.catalog.adapters.http.MAX_PAGE_BYTES", 10),
        ):
            opener.return_value.__enter__.return_value = response
            with self.assertRaisesRegex(SourceError, "oversized_response"):
                self.http.get(self.url)
        self.assertEqual(opener.call_args.kwargs["timeout"], 2)
