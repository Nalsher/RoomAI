import re
from decimal import Decimal
from urllib.parse import quote, urlsplit

from apps.catalog.contracts import SourceError


def clean(text: str) -> str:
    return " ".join(text.split())


def money(value: str) -> Decimal:
    # Validate thousands separators before stripping ordinary, thin or non-breaking spaces.
    value = clean(value)
    if not re.fullmatch(r"(?:[0-9]{1,10}|[0-9]{1,3}(?: [0-9]{3}){1,3})(?:[.,][0-9]{1,2})?", value):
        raise ValueError("Invalid price")
    return Decimal(value.replace(" ", "").replace(",", ".")).quantize(Decimal("0.01"))


def millimetres(value: str, unit: str) -> int | None:
    factors = {"мм": 1, "mm": 1, "см": 10, "cm": 10, "м": 1000, "m": 1000}
    match = re.fullmatch(r"([0-9]{1,7}(?:[.,][0-9]{1,3})?)\s*([a-zа-я]*)", clean(value).lower())
    if not match:
        return None
    factor = factors.get(match[2] or unit.strip().lower())
    if factor:
        mm = Decimal(match[1].replace(",", ".")) * factor
        if 0 < mm < 2**31 and mm == int(mm):
            return int(mm)
    return None


def https_url(url: str, hosts: tuple[str, ...]) -> str:
    if len(url) > 2048 or any(ord(c) <= 32 or c == "\\" for c in url):
        raise ValueError("Malformed URL")
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() not in hosts or parts.path in ("", "/"):
        raise ValueError("URL outside source allowlist")
    return url


def deeplink(template: str, url: str) -> str:
    if template.count("{url}") != 1 or template.count("{") != 1 or template.count("}") != 1:
        raise SourceError("invalid_deeplink")
    try:
        parts = urlsplit(template)
        if not parts.hostname or parts.netloc != parts.hostname or "{" in parts.netloc:
            raise ValueError
        link = template.replace("{url}", quote(url, safe=""))
        if (
            parts.scheme != "https"
            or len(link) > 2048
            or any(ord(c) <= 32 or c == "\\" for c in link)
        ):
            raise ValueError
        return link
    except ValueError as exc:
        raise SourceError("invalid_deeplink") from exc
