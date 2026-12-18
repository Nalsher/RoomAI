import logging

from celery import shared_task

from .contracts import BatchResult, RegionMismatchError, SourceAccessError
from .factory import active_sources, create_adapter
from .service import search_batch

logger = logging.getLogger(__name__)


@shared_task(ignore_result=False)
def search_catalog(positions: list[dict], sources: list[str] | None = None) -> BatchResult:
    """Return one JSON reply to the producer over RabbitMQ RPC."""
    return search_batch(positions, sources)


@shared_task(ignore_result=False)
def read_market_card(url: str, region: str) -> dict:
    """Refresh a selected variant using its original direct link."""
    if "yandex_market" not in active_sources():
        return {"status": "disabled", "product": None}
    try:
        product = create_adapter("yandex_market").get_product(url, region)
        if product is None:
            return {"status": "not_found", "product": None}
        return {"status": "ok", "product": product.to_dict()}
    except SourceAccessError as exc:
        status = exc.reason
    except RegionMismatchError:
        status = "region_mismatch"
    except TimeoutError:
        status = "timeout"
    except Exception as exc:  # noqa: BLE001 - never propagate raw browser errors to RPC
        logger.warning("Market card read failed: %s", type(exc).__name__)
        status = "error"
    return {"status": status, "product": None}
