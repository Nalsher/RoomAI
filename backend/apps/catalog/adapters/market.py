"""Public Market category HTML. No search API, cookies, or card navigation."""

import json
import re
from collections import defaultdict
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from django.utils import timezone
from lxml import etree, html

from apps.catalog.contracts import ProductDTO, SearchRequirements, SourceError, normalize_region

from .http import CatalogHTTP
from .normalize import clean, https_url, money

HOST = "market.yandex.ru"
CATEGORIES = {
    "beds": ("krovati", "Кровати"),
    "sofas": ("myagkiye-divany-i-kushetki", "Мягкие диваны и кушетки"),
    "tables": ("stoly-i-stoliki", "Столы и столики"),
    "wardrobes": ("shkafy", "Шкафы"),
    "lighting": ("svetilniki", "Светильники"),
    "decor": ("dekor-dlya-doma", "Декор для дома"),
}
REGION = "@header-light/DesktopRegion"
SCHEMA = "@marketfront/SearchSchemaOrg"
CART = "@light/AddToCartButton"


def _widgets(page: html.HtmlElement) -> dict[str, list[dict[str, Any]]]:
    groups = defaultdict(list)
    for raw in page.xpath("//noframes/text()"):
        if not any(key in raw for key in (REGION, SCHEMA, CART)):
            continue
        try:
            widgets = json.loads(raw)["widgets"]
            for key in (REGION, SCHEMA, CART):
                groups[key].extend(widgets.get(key, {}).values())
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise SourceError("invalid_listing") from exc
    return groups


def _offer(
    card: html.HtmlElement,
    zone: dict[str, Any],
    button: dict[str, Any],
    item: dict[str, Any],
    category: str,
    checked: datetime,
) -> ProductDTO:
    cart = button["pendingCartItem"]
    sku, shop = zone["marketSku"], zone["shopId"]
    title = clean(item["name"])
    url = https_url(item["url"], (HOST,))
    path = urlsplit(url).path
    if (
        not re.fullmatch(r"/card/[a-z0-9-]+/[0-9]+", path)
        or url != f"https://{HOST}{path}"
        or button["productUrl"].split("?")[0] != path
        or path
        not in {link.split("?")[0] for link in card.xpath('.//a[@data-auto="snippet-link"]/@href')}
        or not re.fullmatch("[0-9]+", sku)
        or not re.fullmatch("[0-9]+", shop)
        or not (item["sku"] == cart["skuId"] == sku)
        or not (zone["wareId"] == button["offerId"] == cart["offerId"])
        or title != clean(cart["name"])
        or title != clean(card.xpath('.//*[@data-auto="snippet-title"]')[0].text_content())
    ):
        raise ValueError("Inconsistent product")

    # The headline price can require a particular bank card. Require independent
    # confirmation of the normal discounted price in the displayed offer's cart data.
    prices = {p["priceType"]: money(p["priceValue"]) for p in zone["additionalPrices"]}
    price = prices["withDiscount"]
    headline = money(str(item["price"]))
    visible = card.xpath('.//*[@data-auto="snippet-price-current"]')[0].text_content()
    if (
        item["priceCurrency"] != "RUB"
        or cart["price"]["currency"] != "RUR"
        or price != money(cart["price"]["valueFmt"])
        or headline != money(visible.removesuffix("₽"))
        or headline != prices.get("yaBank", price)
    ):
        raise ValueError("Inconsistent price")
    count = cart["count"]
    if (
        button["isError"] is not False
        or type(count) is not int
        or count < 0
        or int(button["quantityMaximum"]) != count
        or int(button["quantityMinimum"]) != 1
        or (
            count
            and not card.xpath(
                './/button[@data-auto="cartButton" and not(@disabled) and not(@aria-disabled="true")]'
            )
        )
    ):
        raise ValueError("Unconfirmed availability")
    return ProductDTO(
        source="yandex_market",
        external_id=f"{category}:{sku}:{shop}",
        category=category,
        region="moscow",
        title=title,
        price=price,
        currency="RUB",
        availability=count > 0,
        url=url,
        images=(https_url(item["image"], ("avatars.mds.yandex.net",)),),
        attributes={"sku": sku, "shop_id": shop},
        checked_at=checked,
    )


def parse_listing(data: bytes, category: str) -> list[ProductDTO]:
    try:
        page = html.fromstring(data, parser=html.HTMLParser(encoding="utf-8", no_network=True))
        widgets = _widgets(page)
        if page.xpath("//h1/text()") != [CATEGORIES[category][1]]:
            raise SourceError("missing_listing")
        [location] = widgets[REGION]
        if location["street"] != "Москва" or location["zone"]["regionId"] != 213:
            raise SourceError("region_mismatch")
        [schema] = widgets[SCHEMA]
        items = {(p["sku"], p["url"]): p for p in schema["items"]}
        buttons = {b["offerId"]: b for b in widgets[CART]}
    except (ValueError, KeyError, TypeError, etree.ParserError) as exc:
        raise SourceError("invalid_listing") from exc

    checked = timezone.now()
    products = {}
    for card in page.xpath('//*[@data-zone-name="productSnippet"]'):
        try:
            zone = json.loads(card.attrib["data-zone-data"])
            button = buttons[zone["wareId"]]
            url = f"https://{HOST}" + button["productUrl"].split("?")[0]
            item = items[zone["marketSku"], url]
            product = _offer(card, zone, button, item, category, checked)
        except (ValueError, IndexError, KeyError, TypeError, AttributeError):
            continue
        if products.setdefault(product.external_id, product) != product:
            raise SourceError("duplicate_offer")
    if not products:
        raise SourceError("invalid_offers")
    return list(products.values())


class MarketCatalogAdapter:
    def __init__(self) -> None:
        self.http = CatalogHTTP(HOST, timeout=10)

    def search(self, requirements: SearchRequirements, region: str) -> list[ProductDTO]:
        if normalize_region(region) != "moscow":
            raise SourceError("region_unsupported")
        slug, _ = CATEGORIES[requirements.category]
        data = self.http.get(f"https://{HOST}/category/{slug}")
        products = parse_listing(data, requirements.category)
        return [p for p in products if requirements.matches(p)]

    def get_product(self, external_id: str, region: str) -> ProductDTO | None:
        category = external_id.partition(":")[0]
        if category not in CATEGORIES or not re.fullmatch(r"[a-z]+:[0-9]+:[0-9]+", external_id):
            return None
        products = self.search(SearchRequirements(category, available_only=False), region)
        return next((p for p in products if p.external_id == external_id), None)
