from typing import cast

from django.conf import settings
from django.utils.module_loading import import_string

from .contracts import SourceError, StoreAdapter


def create_adapter(source: str) -> StoreAdapter:
    config = settings.FURNITURE_ADAPTERS.get(source)
    if not config:
        raise SourceError("not_configured")
    adapter_class = import_string(config["adapter"])
    return cast(StoreAdapter, adapter_class(**config["options"]))
