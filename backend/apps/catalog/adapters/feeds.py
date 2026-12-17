"""Offline adapters for authorized regional YML exports. No platform APIs assumed."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import ClassVar

from django.utils import timezone
from lxml import etree

from apps.catalog.contracts import (
    Dimensions,
    ProductDTO,
    SearchRequirements,
    SourceError,
    normalize_region,
)

from .normalize import clean, https_url, millimetres, money

MAX_FEED_BYTES = 16 * 1024 * 1024
CATEGORY_NAMES = {
    "диваны": "sofas",
    "кровати": "beds",
    "столы": "tables",
    "шкафы": "wardrobes",
    "освещение": "lighting",
    "декор": "decor",
}


def _category_map(shop: etree._Element) -> dict[str, str]:
    categories = {node.get("id"): node for node in shop.findall("categories/category")}
    mapping = {}
    for key, node in categories.items():
        for _ in range(12):
            category = CATEGORY_NAMES.get(clean(node.text or "").casefold())
            if category:
                mapping[key] = category
                break
            parent = node.get("parentId")
            if not parent or parent not in categories:
                break
            node = categories[parent]
    return mapping


def _title(node: etree._Element) -> str:
    name = clean(node.findtext("name", ""))
    if name or node.get("type") != "vendor.model":
        return name
    parts = [clean(node.findtext(tag, "")) for tag in ("typePrefix", "vendor", "model")]
    if not all(parts):
        raise ValueError("Incomplete vendor.model offer")
    return " ".join(parts)


class FeedAdapter:
    source: ClassVar[str]
    hosts: ClassVar[tuple[str, ...]]

    def __init__(self, *, directory: Path, image_hosts: tuple[str, ...]) -> None:
        self.directory = directory
        self.image_hosts = self.hosts + image_hosts

    def _offer(
        self, node: etree._Element, category: str, region: str, checked_at: datetime
    ) -> ProductDTO:
        if node.get("region") and normalize_region(node.get("region")) != region:
            raise ValueError("Wrong offer region")
        attrs = {}
        sizes = {}
        for param in node.findall("param"):
            name = clean(param.get("name", ""))
            value = clean(param.text or "")
            unit = param.get("unit", "")
            if name and value:
                attrs[name] = clean(f"{value} {unit}")
                if name.casefold() in ("ширина", "глубина", "высота"):
                    sizes[name.casefold()] = millimetres(value, unit)
        # YML dimensions can refer to packaging. Use only explicit product parameters.
        return ProductDTO(
            source=self.source,
            external_id=node.attrib["id"].strip(),
            title=_title(node),
            category=category,
            price=money(node.findtext("price", "")),
            currency=node.findtext("currencyId", "").strip(),
            availability={"true": True, "false": False}[node.attrib["available"]],
            url=https_url(node.findtext("url", "").strip(), self.hosts),
            images=tuple(
                dict.fromkeys(
                    https_url((img.text or "").strip(), self.image_hosts)
                    for img in node.findall("picture")
                )
            ),
            dimensions=Dimensions(sizes.get("ширина"), sizes.get("глубина"), sizes.get("высота")),
            attributes=attrs,
            description=clean(node.findtext("description", "")),
            region=region,
            checked_at=checked_at,
        )

    def _read(self, region: str) -> list[ProductDTO]:
        path = self.directory / self.source / f"{region}.xml"
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_FEED_BYTES + 1)
        except OSError as exc:
            raise SourceError("feed_unavailable") from exc
        if len(data) > MAX_FEED_BYTES:
            raise SourceError("feed_too_large")
        try:
            parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
            root = etree.fromstring(data, parser)
            if root.tag != "yml_catalog" or root.getroottree().docinfo.doctype:
                raise ValueError
            if root.get("region") and normalize_region(root.get("region")) != region:
                raise SourceError("region_mismatch")
            checked_at = datetime.fromisoformat(root.attrib["date"])
            if checked_at.utcoffset() is None:
                raise ValueError
            if not timedelta() <= timezone.now() - checked_at < timedelta(days=1):
                raise SourceError("feed_expired")
            shop = root.find("shop")
            if shop is None or shop.find("offers") is None or shop.find("categories") is None:
                raise ValueError
        except (etree.XMLSyntaxError, ValueError, KeyError) as exc:
            raise SourceError("invalid_feed") from exc
        categories = _category_map(shop)
        offers = shop.findall("offers/offer")
        products = {}
        for offer in offers:
            try:
                category = categories[offer.findtext("categoryId", "")]
                product = self._offer(offer, category, region, checked_at)
            except (KeyError, ValueError):
                continue
            if product.external_id in products:
                raise SourceError("duplicate_offer")
            products[product.external_id] = product
        if offers and not products:
            raise SourceError("invalid_offers")
        return list(products.values())

    def search(self, requirements: SearchRequirements, region: str) -> list[ProductDTO]:
        return [p for p in self._read(normalize_region(region)) if requirements.matches(p)]

    def get_product(self, external_id: str, region: str) -> ProductDTO | None:
        products = self._read(normalize_region(region))
        return next((p for p in products if p.external_id == external_id), None)


class HoffAdapter(FeedAdapter):
    source = "hoff"
    hosts = ("hoff.ru", "www.hoff.ru")


class LemanaAdapter(FeedAdapter):
    source = "lemana"
    hosts = ("lemanapro.ru", "www.lemanapro.ru")


class WildberriesAdapter(FeedAdapter):
    source = "wildberries"
    hosts = ("wildberries.ru", "www.wildberries.ru")


class YandexMarketAdapter(FeedAdapter):
    source = "yandex_market"
    hosts = ("market.yandex.ru",)
