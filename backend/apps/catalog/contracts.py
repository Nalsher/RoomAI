"""Public catalog types. The Celery boundary uses integers and JSON nulls."""

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, Protocol, TypedDict, runtime_checkable
from urllib.parse import urlsplit


def _positive(value: int | None) -> None:
    if value is not None and (type(value) is not int or value <= 0):
        raise ValueError("Expected a positive integer or null")


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected non-empty text")
    return value.strip()


def _link(value: str) -> None:
    url = urlsplit(_text(value))
    if url.scheme != "https" or not url.hostname or url.username is not None:
        raise ValueError("Expected an HTTPS URL without credentials")


class SourceAccessError(Exception):
    """Stop the batch for this source without discarding earlier matches."""

    def __init__(self, reason: Literal["captcha", "access_denied"]) -> None:
        super().__init__(reason)
        self.reason = reason


class RegionMismatchError(Exception):
    """The requested city could not be verified on the page."""


@dataclass(frozen=True, slots=True)
class Dimensions:
    width_mm: int | None = None
    depth_mm: int | None = None
    height_mm: int | None = None

    def __post_init__(self) -> None:
        for value in (self.width_mm, self.depth_mm, self.height_mm):
            _positive(value)


@dataclass(frozen=True, slots=True)
class ProductDTO:
    source: str
    external_id: str
    title: str
    region: str
    url: str | None = None
    price_kopecks: int | None = None
    images: tuple[str, ...] | None = None
    dimensions: Dimensions = field(default_factory=Dimensions)
    availability: bool | None = None
    checked_at: datetime | None = None
    category: str | None = None
    attributes: dict[str, str] | None = None
    currency: str = "RUB"
    sku: str | None = None
    offer_id: str | None = None
    variant_id: str | None = None
    price_regular: int | None = None
    price_pay: int | None = None
    price_reference: int | None = None
    price_type: Literal["regular", "pay"] | None = None
    delivery_context: str | None = None
    delivery_confirmed: bool | None = None
    delivery_cost_kopecks: int | None = None
    delivery_eta: str | None = None
    delivery_cost_requires_address: bool | None = None
    delivery_eta_requires_address: bool | None = None

    def __post_init__(self) -> None:
        for text in (self.source, self.external_id, self.title, self.region):
            _text(text)
        if self.currency != "RUB" or not isinstance(self.dimensions, Dimensions):
            raise ValueError("Invalid catalog units")
        for amount in (
            self.price_kopecks,
            self.price_regular,
            self.price_pay,
            self.price_reference,
        ):
            _positive(amount)
        for key in (
            self.sku,
            self.offer_id,
            self.variant_id,
            self.delivery_context,
            self.delivery_eta,
        ):
            if key is not None:
                _text(key)
        for flag in (
            self.delivery_confirmed,
            self.delivery_cost_requires_address,
            self.delivery_eta_requires_address,
        ):
            if flag is not None and type(flag) is not bool:
                raise ValueError("Invalid delivery flag")
        cost = self.delivery_cost_kopecks
        if cost is not None and (type(cost) is not int or cost < 0):
            raise ValueError("Invalid delivery cost")
        if self.price_type is not None:
            current = {"regular": self.price_regular, "pay": self.price_pay}
            if self.price_kopecks is None or current.get(self.price_type) != self.price_kopecks:
                raise ValueError("Selected price must match its confirmed type")
        elif self.source == "yandex_market" and self.price_kopecks is not None:
            raise ValueError("Unclassified Market price")
        if self.availability is not None and type(self.availability) is not bool:
            raise ValueError("Expected boolean availability or null")
        if self.url is not None:
            _link(self.url)
        if self.images is not None:
            if not isinstance(self.images, tuple):
                raise ValueError("Expected an image tuple or null")
            for image in self.images:
                _link(image)
        if self.checked_at is not None and self.checked_at.utcoffset() is None:
            raise ValueError("Missing timezone")
        if self.category is not None:
            _text(self.category)
        if self.attributes is not None:
            for name, value in self.attributes.items():
                _text(name)
                _text(value)

    @classmethod
    def from_dict(cls, data: dict) -> "ProductDTO":
        fields = data.copy()
        fields["dimensions"] = Dimensions(**fields.get("dimensions", {}))
        if fields.get("images") is not None:
            fields["images"] = tuple(fields["images"])
        if fields.get("checked_at") is not None:
            fields["checked_at"] = datetime.fromisoformat(fields["checked_at"])
        return cls(**fields)

    @property
    def price(self) -> Decimal | None:
        """Exact RUB amount for the existing Django model."""
        return None if self.price_kopecks is None else Decimal(self.price_kopecks).scaleb(-2)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["images"] = None if self.images is None else list(self.images)
        data["checked_at"] = (
            self.checked_at.astimezone(UTC).isoformat() if self.checked_at else None
        )
        return data


@dataclass(frozen=True, slots=True)
class SearchRequirements:
    query: str
    max_price_kopecks: int | None = None
    max_width_mm: int | None = None
    max_depth_mm: int | None = None
    max_height_mm: int | None = None

    def __post_init__(self) -> None:
        _text(self.query)
        for limit in (
            self.max_price_kopecks,
            self.max_width_mm,
            self.max_depth_mm,
            self.max_height_mm,
        ):
            _positive(limit)

    def accepts(self, product: ProductDTO) -> bool:
        # A missing measurement cannot prove that the piece fits a hard limit.
        bounds = (
            (self.max_price_kopecks, product.price_kopecks),
            (self.max_width_mm, product.dimensions.width_mm),
            (self.max_depth_mm, product.dimensions.depth_mm),
            (self.max_height_mm, product.dimensions.height_mm),
        )
        return product.availability is not False and all(
            limit is None or (value is not None and value <= limit) for limit, value in bounds
        )


@dataclass(frozen=True, slots=True)
class Position:
    id: str
    city: str
    requirements: SearchRequirements

    @classmethod
    def from_dict(cls, data: dict) -> "Position":
        if not isinstance(data, dict):
            raise TypeError("Expected a position object")
        fields = data.copy()
        key = fields.pop("id", None)
        city = _text(fields.pop("city", None))
        query = _text(fields.pop("query", None))
        try:
            limits = SearchRequirements(query=query, **fields)
        except TypeError as exc:
            raise ValueError("Unknown search parameter") from exc
        return cls(str(key) if type(key) is int else _text(key), city, limits)


class SourceResult(TypedDict):
    status: str
    positions: dict[str, str]


class BatchResult(TypedDict):
    candidates: dict[str, list[dict]]
    sources: dict[str, SourceResult]


@runtime_checkable
class StoreAdapter(Protocol):
    def search(self, requirements: SearchRequirements, region: str) -> list[ProductDTO]: ...

    def get_product(self, external_id: str, region: str) -> ProductDTO | None: ...
