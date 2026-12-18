import logging
from dataclasses import dataclass
from enum import StrEnum

from django.conf import settings

from .adapters import PendingAdapter
from .contracts import (
    BatchResult,
    Position,
    ProductDTO,
    RegionMismatchError,
    SourceAccessError,
    SourceResult,
    StoreAdapter,
)
from .factory import active_sources, create_adapter

logger = logging.getLogger(__name__)


class Status(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    NOT_IMPLEMENTED = "not_implemented"
    DISABLED = "disabled"
    UNKNOWN = "unknown_source"
    TIMEOUT = "timeout"
    ERROR = "error"
    CAPTCHA = "captcha"
    ACCESS_DENIED = "access_denied"
    REGION_MISMATCH = "region_mismatch"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class SourceReport:
    positions: dict[str, Status]

    def to_dict(self) -> SourceResult:
        states = set(self.positions.values())
        if blocked := states & {Status.CAPTCHA, Status.ACCESS_DENIED}:
            overall = blocked.pop()
        elif len(states) == 1:
            overall = states.pop()
        else:
            overall = Status.PARTIAL if Status.OK in states else Status.ERROR
        return {
            "status": overall.value,
            "positions": {k: v.value for k, v in self.positions.items()},
        }


def _search(adapter: StoreAdapter, source: str, position: Position) -> list[dict]:
    items = adapter.search(position.requirements, position.city)
    results = []
    for item in items:
        if (
            not isinstance(item, ProductDTO)
            or item.source != source
            or item.region != position.city
        ):
            raise ValueError("Mismatched product source or city")
        if position.requirements.accepts(item):
            results.append(item.to_dict())
    return results


def _run_source(
    source: str, positions: list[Position], active: set[str], candidates: dict[str, list[dict]]
) -> SourceReport:
    def unavailable(status: Status) -> SourceReport:
        return SourceReport({p.id: status for p in positions})

    if source not in settings.CATALOG_ADAPTERS:
        return unavailable(Status.UNKNOWN)
    try:
        adapter = create_adapter(source)
    except Exception as exc:  # noqa: BLE001 - isolate third-party adapter failures
        logger.warning("Catalog initialization failed: %s %s", source, type(exc).__name__)
        return unavailable(Status.ERROR)
    if isinstance(adapter, PendingAdapter):
        return unavailable(Status.NOT_IMPLEMENTED)
    if source not in active:
        return unavailable(Status.DISABLED)

    states = {}
    for index, position in enumerate(positions):
        try:
            matches = _search(adapter, source, position)
        except SourceAccessError as exc:
            states[position.id] = Status(exc.reason)
            states.update({p.id: Status.SKIPPED for p in positions[index + 1 :]})
            break
        except RegionMismatchError:
            states[position.id] = Status.REGION_MISMATCH
        except NotImplementedError:
            states[position.id] = Status.NOT_IMPLEMENTED
        except TimeoutError:
            states[position.id] = Status.TIMEOUT
        except Exception as exc:  # noqa: BLE001 - isolate third-party adapter failures
            # A provider may expose tokens or personal data in its error message.
            logger.warning("Catalog search failed: %s %s", source, type(exc).__name__)
            states[position.id] = Status.ERROR
        else:
            candidates[position.id].extend(matches)
            states[position.id] = Status.OK
    return SourceReport(states)


def search_batch(positions: list[dict], sources: list[str] | None = None) -> BatchResult:
    if not isinstance(positions, list) or not positions:
        raise ValueError("Expected a non-empty list of positions")
    batch = [Position.from_dict(row) for row in positions]
    candidates: dict[str, list[dict]] = {p.id: [] for p in batch}
    if len(candidates) != len(batch):
        raise ValueError("Duplicate position ID")

    if sources is None:
        sources = list(settings.CATALOG_ADAPTERS)
    if (
        not isinstance(sources, list)
        or not sources
        or any(not isinstance(slug, str) or not slug.strip() for slug in sources)
    ):
        raise ValueError("Expected a non-empty list of source slugs")

    active = active_sources()
    reports = {
        slug: _run_source(slug, batch, active, candidates).to_dict()
        for slug in dict.fromkeys(sources)
    }
    return {"candidates": candidates, "sources": reports}
