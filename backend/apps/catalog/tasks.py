from celery import shared_task

from .contracts import BatchResult
from .service import search_batch


@shared_task(ignore_result=False)
def search_catalog(positions: list[dict], sources: list[str] | None = None) -> BatchResult:
    """Return one JSON reply to the producer over RabbitMQ RPC."""
    return search_batch(positions, sources)
