"""Public search and selected card only. Based on marketplace-mcp, see market/LICENSE."""

import re
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

from ..contracts import ProductDTO, RegionMismatchError, SearchRequirements
from .market.browser import HOST, ORIGIN, read_page

CITY_IDS = {"барнаул": "197", "москва": "213"}
CARD = re.compile(r"/card/[\w-]+/([0-9]+)/?")
TRACKING = {
    "cpc",
    "from",
    "showuid",
    "show-uid",
    "from-show-uid",
    "sponsored",
    "sponsoredurl",
    "cpm-adv",
    "cpa",
    "clid",
    "ysclid",
}
AMOUNT = r"([0-9]{1,3}(?: [0-9]{3})+|[0-9]+)(?:[,.]([0-9]{1,2}))?\s*₽"
PAY = r"(?:с (?:картой )?(?:яндекс\s*)?(?:пэй|pay)|по карте яндекс пэй)"
REGULAR = r"(?:обычная цена|без (?:карты )?(?:яндекс\s*)?(?:пэй|pay)|другими способами)"


def card_link(reference: str) -> tuple[str, str, dict[str, str]]:
    parsed = urlsplit(urljoin(ORIGIN, reference))
    match = CARD.fullmatch(parsed.path)
    if parsed.scheme != "https" or parsed.netloc != HOST or not match:
        raise ValueError("Expected a direct Market card")
    pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=100)
        if k.lower() not in TRACKING | {"lr"} and not k.lower().startswith("utm_")
    ]
    url = parsed._replace(query=urlencode(pairs), fragment="").geturl()
    params = {}
    for key, value in pairs:
        if key.lower() in params and params[key.lower()] != value:
            raise ValueError("Ambiguous Market card parameters")
        params[key.lower()] = value
    return url, match[1], params


def _rubles(value: str) -> int | None:
    raw = str(value).strip().replace(" ", "").replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", raw):
        return None
    return int(Decimal(raw) * 100) or None


def _unique(values: list) -> int | None:
    known = {_rubles(value) for value in values} - {None}
    return known.pop() if len(known) == 1 else None


def prices(evidence: dict) -> dict:
    """Only explicit labels on the same tile/price area qualify. Ignore JSON-LD price."""
    text = " ".join(evidence.get("text", "").lower().split())

    def labeled(pattern: str) -> list[str]:
        matches = re.findall(pattern + r"\s*[:—-]?\s*" + AMOUNT, text)
        if suffix := re.fullmatch(AMOUNT + r"\s*" + pattern, text):
            matches.append(suffix.groups())
        return [whole + "." + (fraction or "0") for whole, fraction in matches]

    pay = _unique(labeled(PAY) + evidence.get("bank", []))
    regular = _unique(labeled(REGULAR))
    reference = _unique(["".join(x.split()).removesuffix("₽") for x in evidence.get("crossed", [])])
    result = {"price_regular": regular, "price_pay": pay, "price_reference": reference}
    if pay is not None and (regular is None or pay < regular):
        result.update(price_type="pay", price_kopecks=pay)
    elif regular is not None:
        result.update(price_type="regular", price_kopecks=regular)
    return result


def _identity(*values: object) -> str | None:
    found = {str(v) for v in values if v is not None and v != ""}
    if len(found) > 1:
        raise ValueError("Market changed selected variant")
    return found.pop() if found else None


def _product(row: dict, page: dict, region: str, selected: str | None = None) -> ProductDTO:
    url, key, params = card_link(row["url"])
    if selected:
        url, requested_key, requested = card_link(selected)
        if key != requested_key or any(params.get(k) != v for k, v in requested.items()):
            raise ValueError("Market redirected to a different selection")
    availability = row.get("available")
    if row.get("availability"):
        availability = {
            "instock": True,
            "limitedavailability": True,
            "outofstock": False,
            "soldout": False,
            "discontinued": False,
        }.get(row["availability"].rsplit("/", 1)[-1].lower())
    image = row.get("image")
    if image:
        image = urljoin(ORIGIN, image)
    return ProductDTO(
        source="yandex_market",
        external_id=key,
        title=row["title"],
        region=region,
        url=url,
        sku=_identity(row.get("sku"), row.get("schemaSku"), params.get("sku"), params.get("skuid")),
        offer_id=_identity(
            row.get("offer"),
            row.get("schemaOffer"),
            params.get("do-waremd5"),
            params.get("wareid"),
            params.get("offerid"),
        ),
        variant_id=_identity(row.get("variant"), params.get("variantid")),
        images=(image,) if image and image.startswith("https://") else None,
        availability=availability,
        checked_at=datetime.now(UTC),
        delivery_context=page["city"],
        delivery_cost_requires_address=page["needsAddress"] or None,
        delivery_eta_requires_address=page["needsAddress"] or None,
        **prices(row["prices"]),
    )


def _read(url: str, region: str, *, card: bool) -> dict:
    city = region.strip().casefold()
    if city not in CITY_IDS:
        raise RegionMismatchError
    page = read_page(url + ("&" if "?" in url else "?") + "lr=" + CITY_IDS[city], card=card)
    if page["city"].casefold() != city:
        raise RegionMismatchError
    return page


class YandexMarketAdapter:
    def search(self, requirements: SearchRequirements, region: str) -> list[ProductDTO]:
        text = requirements.query.strip()
        if len(text) > 200:
            raise ValueError("Market query too long")
        page = _read(ORIGIN + "/search?" + urlencode({"text": text}), region, card=False)
        items = []
        for row in page["rows"]:
            try:
                item = _product(row, page, region)
            except ValueError:
                continue
            items.append(item)
        if page["rows"] and not items:
            raise ValueError("Invalid Market results")
        return [item for item in items if requirements.accepts(item)]

    def get_product(self, external_id: str, region: str) -> ProductDTO | None:
        if external_id.isascii() and external_id.isdigit():
            matches = [
                item.url
                for item in self.search(SearchRequirements(external_id), region)
                if item.external_id == external_id
            ]
            if len(matches) != 1:
                return None
            external_id = matches[0]
        url, _, _ = card_link(external_id)
        page = _read(url, region, card=True)
        return _product(page["rows"][0], page, region, selected=url)
