from django.conf import settings
from django.utils.module_loading import import_string

from .adapters import PendingAdapter
from .contracts import StoreAdapter
from .models import ProductSource

REQUIRED_SOURCES = ("divan", "lemana", "yandex_market", "wildberries")


def create_adapter(source: str) -> StoreAdapter:
    # Only import paths from trusted settings, never from a task message.
    adapter_class = import_string(settings.CATALOG_ADAPTERS[source])
    adapter = adapter_class()
    if not isinstance(adapter, StoreAdapter):
        raise TypeError("Catalog adapter must define search and get_product")
    return adapter


def active_sources() -> set[str]:
    return set(ProductSource.objects.filter(is_active=True).values_list("slug", flat=True))


def launch_blockers() -> dict[str, str]:
    active = active_sources()
    blockers = {}
    for slug in REQUIRED_SOURCES:
        if slug not in settings.CATALOG_ADAPTERS:
            blockers[slug] = "unregistered"
            continue
        try:
            adapter = create_adapter(slug)
        except Exception:  # noqa: BLE001 - report all broken sources in one check
            blockers[slug] = "error"
            continue
        if isinstance(adapter, PendingAdapter):
            blockers[slug] = "not_implemented"
        elif slug not in active:
            blockers[slug] = "disabled"
        elif slug not in settings.CATALOG_VERIFIED_SOURCES:
            blockers[slug] = "unverified"
    return blockers
