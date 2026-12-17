"""Public Divan.ru category pages and individual product JSON-LD."""

import json
import re
from collections.abc import Iterator
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from django.utils import timezone
from lxml import etree, html

from apps.catalog.contracts import (
    REGIONS,
    Dimensions,
    ProductDTO,
    SearchRequirements,
    SourceError,
    normalize_region,
)

from .http import CatalogHTTP
from .normalize import clean, https_url, millimetres, money

BASE = "https://www.divan.ru"
CATEGORIES = {
    "sofas": "divany",
    "beds": "krovati",
    "tables": "stoly",
    "wardrobes": "shkafy",
    "lighting": "svet",
    "decor": "dekor",
}
REGION_PATHS = {"moscow": "", "saint-petersburg": "/sankt-peterburg"}
STOCK = {
    "https://schema.org/InStock": True,
    "https://schema.org/OutOfStock": False,
    "https://schema.org/SoldOut": False,
    "https://schema.org/Discontinued": False,
    "https://schema.org/PreOrder": False,
}
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,254}")


def _page(data: bytes) -> html.HtmlElement:
    try:
        return html.fromstring(data, parser=html.HTMLParser(encoding="utf-8", no_network=True))
    except (ValueError, etree.ParserError) as exc:
        raise SourceError("invalid_html") from exc


def _json_ld(page: html.HtmlElement) -> Iterator[dict[str, Any]]:
    for text in page.xpath('//script[@type="application/ld+json"]/text()'):
        try:
            obj = json.loads(text)
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict):
            yield obj


def _region(page: html.HtmlElement) -> str:
    nodes = page.xpath('//*[@data-testid="top-line-region-selector"]')
    if len(nodes) == 1:
        return clean(nodes[0].text_content())
    raise SourceError("missing_region")


def _category(text: str, fallback: str | None = None) -> str:
    # Some product types (e.g. lamps) are cross-listed in decor.
    text = text.casefold()
    for category, pattern in (
        ("sofas", r"\b(диван|кушетк)"),
        ("beds", r"\bкроват"),
        ("tables", r"\bстол(?!ов)"),
        ("wardrobes", r"\b(шкаф|витрин)"),
        ("lighting", r"\b(ламп|торшер|светильник|люстр|бра\b|освещен)"),
        (
            "decor",
            r"\b(подуш|ковр|ковё|плед|покрывал|ваз|постер|декор|зеркал|текстил|картин|панно)",
        ),
    ):
        if re.search(pattern, text):
            return category
    if fallback:
        return fallback
    raise SourceError("unmapped_category")


def _attributes(card: html.HtmlElement) -> dict[str, str]:
    attributes = {}
    for row in card.xpath(".//li"):
        spans = row.xpath("./span")
        if len(spans) >= 2:
            attributes[clean(spans[0].text_content())] = clean(spans[-1].text_content())
    return attributes


def _dimensions(attributes: dict[str, str], category: str) -> Dimensions:
    # Divan lists Д × Ш (× В). Do not use sleeping area, infer missing units
    # or guess how to interpret a corner sofa with four measurements.
    size = attributes.get("Размеры (ДхШхВ), см") or attributes.get("Размеры (ДхШ), см", "")
    values = re.split("[xх×]", size)
    if len(values) not in (2, 3):
        return Dimensions()
    length, width = (millimetres(v, "см") for v in values[:2])
    height = millimetres(values[2], "см") if len(values) == 3 else None
    if category == "beds":
        return Dimensions(width, length, height)
    return Dimensions(length, width, height)


def _product(
    item: dict[str, Any],
    category: str,
    region: str,
    checked_at: datetime,
    attributes: dict[str, str],
    title: str,
) -> ProductDTO:
    url = https_url(item["url"], ("www.divan.ru",))
    slug = url.removeprefix(BASE + "/product/")
    if not SLUG.fullmatch(slug) or item["@type"] != "Product":
        raise ValueError("Invalid Divan product link")
    offer = item["offers"]
    if offer["@type"] != "Offer" or offer.get("url", url) != url:
        raise ValueError("Expected an individual offer")
    images = item["image"]
    if isinstance(images, str):
        images = [images]
    return ProductDTO(
        source="divan",
        external_id=slug,
        category=category,
        title=clean(title),
        price=money(str(offer["price"])),
        currency=offer["priceCurrency"],
        availability=STOCK[offer["availability"]],
        url=url,
        images=tuple(dict.fromkeys(https_url(img, ("cdn.servicecdn.ru",)) for img in images)),
        attributes=attributes,
        dimensions=_dimensions(attributes, category),
        checked_at=checked_at,
        region=region,
    )


def _variant(page: html.HtmlElement, url: str) -> dict[str, Any]:
    for obj in _json_ld(page):
        variants = obj.get("hasVariant", [obj])
        if not isinstance(variants, list):
            continue
        for item in variants:
            if not isinstance(item, dict) or item.get("@type") != "Product":
                continue
            if item.get("url") == url:
                return item
            # Standalone Product markup may publish the URL only on its Offer.
            offer = item.get("offers")
            if (
                "url" not in item
                and item.get("@id") == url + "#product"
                and isinstance(offer, dict)
                and offer.get("url") == url
            ):
                return {**item, "url": url}
    raise SourceError("missing_product")


def _details(page: html.HtmlElement, item: dict[str, Any]) -> dict[str, str]:
    attributes = {
        key: clean(str(item[key]))
        for key in ("sku", "category", "color", "material")
        if item.get(key)
    }
    for key in ("Цвет", "Каркас", "Механизм трансформации"):
        text = page.xpath(
            "//span[normalize-space(.)=$key]/following-sibling::span[1]/text()",
            key=key + ":",
        )
        if text:
            attributes[key] = clean(text[0])
    size = page.xpath('//span[normalize-space(.)="Размеры:"]/following-sibling::span/text()')
    dims = re.fullmatch(
        r"Длина ([\d,.]+) см х Ширина ([\d,.]+) см(?: х Высота ([\d,.]+) см)?",
        clean(" ".join(size)),
    )
    if dims:
        label = "Размеры (ДхШхВ), см" if dims[3] else "Размеры (ДхШ), см"
        attributes[label] = " x ".join(value for value in dims.groups() if value)
    return attributes


class DivanAdapter:
    def __init__(self, *, pages: int = 1, timeout: float = 6) -> None:
        if not 1 <= pages <= 3 or not 0 < timeout <= 20:
            raise ValueError("Invalid Divan page or timeout limit")
        self.http = CatalogHTTP("www.divan.ru", timeout)
        self.pages = pages

    def search(self, requirements: SearchRequirements, region: str) -> list[ProductDTO]:
        region = normalize_region(region)
        path = f"{REGION_PATHS[region]}/category/{CATEGORIES[requirements.category]}"
        products = {}
        for number in range(1, self.pages + 1):
            url = BASE + path + (f"/page-{number}" if number > 1 else "")
            page = _page(self.http.get(url))
            if _region(page) != REGIONS[region]:
                raise SourceError("region_mismatch")
            for product in self._listing(page, url, requirements.category, region):
                if requirements.matches(product):
                    products[product.external_id] = product
            if f"{path}/page-{number + 1}" not in page.xpath("//a/@href"):
                break
        return list(products.values())

    @staticmethod
    def _listing(page: html.HtmlElement, url: str, category: str, region: str) -> list[ProductDTO]:
        checked_at = timezone.now()
        items = next(
            (
                obj.get("itemListElement")
                for obj in _json_ld(page)
                if obj.get("@type") == "ItemList" and obj.get("@id") == url + "#itemlist"
            ),
            None,
        )
        if not isinstance(items, list):
            raise SourceError("missing_listing")
        cards = {
            card.find(".//a").get("href"): card
            for card in page.xpath('//*[@data-testid="product-card"][.//a]')
        }
        products = []
        for entry in items:
            try:
                item = entry["item"]
                card = cards[urlsplit(item["url"]).path]
                titles = [clean(link.text_content()) for link in card.xpath(".//a")]
                title = max(
                    (text for text in titles if text and text != "Купить"),
                    default=item["name"],
                    key=len,
                )
                product = _product(
                    item,
                    _category(title, category),
                    region,
                    checked_at,
                    _attributes(card),
                    title,
                )
                visible = card.xpath('.//*[@data-testid="price"]/text()')[0]
                if money(visible) == product.price:
                    products.append(product)
            except (KeyError, ValueError, IndexError, TypeError, AttributeError):
                # Discard unverified cards without losing the rest of the page.
                continue
        if items and not products:
            raise SourceError("invalid_offers")
        return products

    def get_product(self, external_id: str, region: str) -> ProductDTO | None:
        region = normalize_region(region)
        if not SLUG.fullmatch(external_id):
            raise ValueError("Invalid Divan identifier")
        url = f"{BASE}/product/{external_id}"
        try:
            page = _page(self.http.get(url))
        except SourceError as exc:
            if exc.code == "http_404":
                return None
            raise
        item = _variant(page, url)
        try:
            category = _category(f"{item.get('category', '')} {item['name']}")
            if _region(page) != REGIONS[region]:
                # Detail URLs are shared. Never substitute the default city's price.
                products = self.search(SearchRequirements(category, available_only=False), region)
                return next((p for p in products if p.external_id == external_id), None)
            attributes = _details(page, item)
            return _product(item, category, region, timezone.now(), attributes, item["name"])
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise SourceError("invalid_product") from exc
