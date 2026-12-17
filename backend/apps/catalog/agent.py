import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import timedelta
from functools import lru_cache
from threading import Lock
from time import monotonic

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist
from django.db import DatabaseError, transaction
from django.utils import timezone
from redis.exceptions import RedisError

from .adapters.normalize import deeplink
from .contracts import Dimensions, ProductDTO, SearchRequirements, SourceError, normalize_region
from .factory import create_adapter
from .models import Category, Product, ProductSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchResult:
    products: list[ProductDTO]
    statuses: dict[str, str]


class CircuitBreaker:
    """One recovery probe per process after three consecutive failures."""

    def __init__(self) -> None:
        self.lock = Lock()
        self.failures = 0
        self.open_until = 0.0

    def before_request(self) -> None:
        with self.lock:
            if self.open_until > monotonic():
                raise SourceError("circuit_open")
            if self.open_until:
                self.open_until = float("inf")

    def record(self, success: bool) -> None:
        with self.lock:
            if success:
                self.failures = 0
                self.open_until = 0
            else:
                self.failures += 1
                if self.failures >= 3:
                    self.open_until = monotonic() + 60


@lru_cache(maxsize=32)
def _breaker(source: str, region: str) -> CircuitBreaker:
    return CircuitBreaker()


def _fetch(source: str, category: str, region: str) -> list[ProductDTO]:
    # Only network/file work runs on the pool. Django connections stay on the caller thread.
    breaker = _breaker(source, region)
    breaker.before_request()
    try:
        # Keep out-of-stock items in the partition so a price filter cannot hide stock changes.
        batch = create_adapter(source).search(
            SearchRequirements(category, available_only=False), region
        )
        if any((p.source, p.category, p.region) != (source, category, region) for p in batch):
            raise SourceError("invalid_partition")
        if len({p.external_id for p in batch}) != len(batch):
            raise SourceError("duplicate_offer")
    except Exception:
        breaker.record(False)
        raise
    breaker.record(True)
    return batch


def _with_link(product: ProductDTO, source: ProductSource) -> ProductDTO:
    template = settings.FURNITURE_DEEPLINKS.get(source.slug)
    link = deeplink(template, product.url) if template and source.affiliate_enabled else None
    return replace(product, affiliate_url=link)


def _dto(row: Product, source: ProductSource, category: str) -> ProductDTO:
    return _with_link(
        ProductDTO(
            source=source.slug,
            category=category,
            region=row.region,
            external_id=row.external_id,
            title=row.title,
            description=row.description,
            price=row.price,
            currency="RUB",
            url=row.url,
            images=tuple(row.images),
            availability=row.is_available,
            dimensions=Dimensions(row.width_mm, row.depth_mm, row.height_mm),
            attributes=row.attributes,
            checked_at=row.checked_at,
        ),
        source,
    )


def _key(source: str, category: str, region: str) -> str:
    mode = f":{settings.YANDEX_MARKET_MODE}" if source == "yandex_market" else ""
    return f"catalog:v1:{source}{mode}:{region}:{category}"


def _cached(source: ProductSource, category: str, region: str) -> list[ProductDTO] | None:
    try:
        ids = cache.get(_key(source.slug, category, region))
    except (RedisError, OSError):
        logger.warning('{"event":"catalog_cache_unavailable","operation":"read"}')
        return None
    if ids is None:
        return None
    rows = Product.objects.filter(pk__in=ids, source=source, category__slug=category, region=region)
    # A cached YML partition must not extend the validity of an almost expired feed.
    cutoff = timezone.now() - timedelta(days=1)
    products = [_dto(row, source, category) for row in rows if row.checked_at > cutoff]
    return products if len(products) == len(ids) else None


def _remember(key: str, ids: list[int]) -> None:
    try:
        cache.set(key, ids, timeout=settings.FURNITURE_CACHE_TTL)
    except (RedisError, OSError):
        logger.warning('{"event":"catalog_cache_unavailable","operation":"write"}')


@transaction.atomic
def _save(
    source: ProductSource, category: str, region: str, products: list[ProductDTO]
) -> list[ProductDTO]:
    # Serialize writers after I/O. A late response must not overwrite newer regional prices.
    source = ProductSource.objects.select_for_update().get(pk=source.pk)
    if not source.is_active:
        raise SourceError("disabled")
    group = Category.objects.get(slug=category)
    previous = {
        row.external_id: row
        for row in Product.objects.filter(
            source=source, region=region, external_id__in=[p.external_id for p in products]
        )
    }
    fields = (
        "category_id",
        "title",
        "description",
        "price",
        "url",
        "affiliate_url",
        "images",
        "attributes",
        "width_mm",
        "depth_mm",
        "height_mm",
        "is_available",
    )
    rows = []
    changed = []
    verified = []
    for item in products:
        existing = previous.get(item.external_id)
        if existing and existing.checked_at > item.checked_at:
            raise SourceError("outdated_response")
        p = _with_link(item, source)
        candidate = Product(
            source=source,
            category=group,
            region=region,
            external_id=p.external_id,
            title=p.title,
            description=p.description,
            price=p.price,
            url=p.url,
            affiliate_url=p.affiliate_url,
            images=list(p.images),
            attributes=p.attributes,
            width_mm=p.dimensions.width_mm,
            depth_mm=p.dimensions.depth_mm,
            height_mm=p.dimensions.height_mm,
            is_available=p.availability,
            checked_at=p.checked_at,
        )
        if existing and all(getattr(existing, f) == getattr(candidate, f) for f in fields):
            if existing.checked_at < item.checked_at:
                existing.checked_at = item.checked_at
                verified.append(existing)
            rows.append(existing)
        else:
            changed.append(candidate)
            rows.append(candidate)
    if changed:
        Product.objects.bulk_create(
            changed,
            update_conflicts=True,
            unique_fields=["source", "external_id", "region"],
            update_fields=[*fields, "checked_at", "updated_at"],
            batch_size=500,
        )
    if verified:
        Product.objects.bulk_update(verified, ["checked_at"], batch_size=500)
    source.last_sync_at = timezone.now()
    source.save(update_fields=["last_sync_at"])
    ids = [row.pk for row in rows]
    transaction.on_commit(lambda: _remember(_key(source.slug, category, region), ids))
    return [_dto(row, source, category) for row in rows]


class FurnitureSearchAgent:
    def search(
        self,
        requirements: SearchRequirements,
        region: str,
        *,
        sources: tuple[str, ...] | None = None,
        refresh: bool = False,
        limit: int = 20,
    ) -> SearchResult:
        region = normalize_region(region)
        if not 1 <= limit <= 100:
            raise ValueError("Expected a limit between 1 and 100")
        names = tuple(settings.FURNITURE_ADAPTERS) if sources is None else sources
        configured = ProductSource.objects.in_bulk(names, field_name="slug")
        category = requirements.category
        statuses = {}
        products = []
        starts = {}

        def finish(slug: str, status: str, batch: list[ProductDTO]) -> None:
            statuses[slug] = status
            matches = [item for item in batch if requirements.matches(item)]
            products.extend(matches)
            logger.info(
                json.dumps(
                    {
                        "event": "catalog_search",
                        "source": slug,
                        "region": region,
                        "category": category,
                        "status": status,
                        "matches": len(matches),
                        "duration_ms": round((monotonic() - starts[slug]) * 1000),
                    }
                )
            )

        with ThreadPoolExecutor(max_workers=5) as pool:
            pending = {}
            for slug in dict.fromkeys(names):
                starts[slug] = monotonic()
                source = configured.get(slug)
                if (
                    slug not in settings.FURNITURE_ENABLED_SOURCES
                    or not source
                    or not source.is_active
                ):
                    finish(slug, "disabled", [])
                    continue
                try:
                    cached = None if refresh else _cached(source, category, region)
                    if cached is not None:
                        finish(slug, "cache", cached)
                    else:
                        pending[pool.submit(_fetch, slug, category, region)] = source
                except SourceError as exc:
                    finish(slug, exc.code, [])
                except (ValueError, TypeError, DatabaseError) as exc:
                    finish(slug, f"cache_error:{type(exc).__name__}", [])
            for future in as_completed(pending):
                source = pending[future]
                error = future.exception()
                if error is not None:
                    # Isolate unexpected adapter errors without logging raw messages.
                    status = (
                        error.code
                        if isinstance(error, SourceError)
                        else f"error:{type(error).__name__}"
                    )
                    finish(source.slug, status, [])
                    continue
                try:
                    batch = _save(source, category, region, future.result())
                    finish(source.slug, "ok", batch)
                except SourceError as exc:
                    finish(source.slug, exc.code, [])
                except (DatabaseError, ObjectDoesNotExist) as exc:
                    finish(source.slug, f"storage_error:{type(exc).__name__}", [])

        products.sort(key=lambda p: (p.price, p.source, p.external_id))
        return SearchResult(products[:limit], statuses)
