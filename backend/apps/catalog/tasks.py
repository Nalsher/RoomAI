from celery import shared_task

from .agent import FurnitureSearchAgent
from .contracts import SearchRequirements, SourceError


@shared_task
def refresh_catalog(source: str, category: str, region: str) -> str:
    result = FurnitureSearchAgent().search(
        SearchRequirements(category), region, sources=(source,), refresh=True
    )
    status = result.statuses[source]
    if status not in ("ok", "disabled"):
        raise SourceError(status)
    return status
