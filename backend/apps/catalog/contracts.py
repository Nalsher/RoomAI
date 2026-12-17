from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

CATEGORIES = ("sofas", "beds", "tables", "wardrobes", "lighting", "decor")
REGIONS = {"moscow": "Москва", "saint-petersburg": "Санкт-Петербург"}


def normalize_region(value: str) -> str:
    for key, name in REGIONS.items():
        if value.strip().casefold() in (key, name.casefold()):
            return key
    raise ValueError("Unsupported region")


@dataclass(frozen=True, slots=True)
class Dimensions:
    width_mm: int | None = None
    depth_mm: int | None = None
    height_mm: int | None = None


@dataclass(frozen=True, slots=True)
class ProductDTO:
    source: str
    external_id: str
    title: str
    price: Decimal
    currency: str
    url: str
    images: tuple[str, ...]
    availability: bool
    category: str
    region: str
    checked_at: datetime
    dimensions: Dimensions = field(default_factory=Dimensions)
    attributes: dict[str, str] = field(default_factory=dict)
    description: str = ""
    affiliate_url: str | None = None

    def __post_init__(self) -> None:
        if not (0 < len(self.external_id) <= 255 and 0 < len(self.title) <= 512):
            raise ValueError("Invalid product identifier or title")
        if not self.url or not self.images or self.currency != "RUB":
            raise ValueError("Incomplete offer")
        if (
            not self.price.is_finite()
            or not 0 < self.price < 10**10
            or self.price != self.price.quantize(Decimal("0.01"))
        ):
            raise ValueError("Invalid RUB price")
        if self.category not in CATEGORIES or self.region not in REGIONS:
            raise ValueError("Unsupported market")
        if self.checked_at.utcoffset() is None:
            raise ValueError("Price timestamp must include time zone")


@dataclass(frozen=True, slots=True)
class SearchRequirements:
    category: str
    query: str = ""
    min_price: Decimal | None = None
    max_price: Decimal | None = None
    available_only: bool = True

    def __post_init__(self) -> None:
        if self.category not in CATEGORIES:
            raise ValueError("Unsupported category")
        for bound in (self.min_price, self.max_price):
            if bound is not None and (not bound.is_finite() or bound < 0):
                raise ValueError("Invalid price range")
        if self.max_price is not None and self.max_price < (self.min_price or 0):
            raise ValueError("Invalid price range")

    def matches(self, product: ProductDTO) -> bool:
        if self.category != product.category or (self.available_only and not product.availability):
            return False
        if self.min_price is not None and product.price < self.min_price:
            return False
        if self.max_price is not None and product.price > self.max_price:
            return False
        text = " ".join(
            (product.title, product.external_id, *product.attributes.values())
        ).casefold()
        return all(token in text for token in self.query.casefold().split())


class StoreAdapter(Protocol):
    def search(self, requirements: SearchRequirements, region: str) -> list[ProductDTO]: ...

    def get_product(self, external_id: str, region: str) -> ProductDTO | None: ...


class SourceError(Exception):
    """Stable diagnostic code. Never use raw provider messages, URLs or response bodies."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)
