import logging
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from math import ceil
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from django.core.cache import cache
from django.core.cache.backends.locmem import LocMemCache
from redis.exceptions import RedisError

from apps.catalog.contracts import SourceError

from .normalize import https_url

logger = logging.getLogger(__name__)
MAX_PAGE_BYTES = 6 * 1024 * 1024


REQUEST_INTERVAL = 2
_local = LocMemCache("catalog-http", {})


def _reserve(host: str) -> None:
    key = f"catalog:http:{host}"
    for attempt in range(2):
        if _local.get(key) == "paused":
            raise SourceError("rate_limited")
        try:
            if cache.add(key, "busy", timeout=REQUEST_INTERVAL):
                return
            state = cache.get(key)
        except (RedisError, OSError):
            if _local.add(key, "busy", timeout=REQUEST_INTERVAL):
                return
            state = _local.get(key)
        if state == "paused" or attempt:
            raise SourceError("rate_limited")
        time.sleep(REQUEST_INTERVAL)


def _pause(host: str, retry_after: str | None) -> None:
    seconds = 300
    if retry_after:
        try:
            if retry_after.isdigit():
                seconds = max(seconds, int(retry_after))
            else:
                until = parsedate_to_datetime(retry_after)
                seconds = max(seconds, ceil((until - datetime.now(UTC)).total_seconds()))
        except (ValueError, TypeError, OverflowError):
            pass
    key = f"catalog:http:{host}"
    _local.set(key, "paused", timeout=seconds)
    try:
        cache.set(key, "paused", timeout=seconds)
    except (RedisError, OSError):
        logger.warning('{"event":"catalog_cache_unavailable","operation":"pause"}')


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


class CatalogHTTP:
    def __init__(self, host: str, timeout: float = 6) -> None:
        self.host = host
        self.timeout = timeout
        self.opener = build_opener(NoRedirects())

    def get(self, url: str) -> bytes:
        request = Request(
            https_url(url, (self.host,)),
            headers={"User-Agent": "RoomAI/0.1 (+https://github.com/Nalsher/RoomAI)"},
        )
        for attempt in range(3):
            _reserve(self.host)
            try:
                return self._read(request)
            except HTTPError as exc:
                exc.close()
                error = SourceError(f"http_{exc.code}")
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                if exc.code in (401, 403, 429, 498) or retry_after:
                    _pause(self.host, retry_after)
                if exc.code not in (502, 503, 504) or retry_after:
                    raise error from None
            except (TimeoutError, URLError, HTTPException, OSError):
                error = SourceError("network_error")
            if attempt == 2:
                raise error from None
            logger.warning(
                '{"event":"catalog_retry","host":"%s","attempt":%d,"reason":"%s"}',
                self.host,
                attempt + 1,
                error.code,
            )
            time.sleep(0.25 * 2**attempt)
        raise AssertionError("unreachable")

    def _read(self, request: Request) -> bytes:
        deadline = time.monotonic() + self.timeout
        with self.opener.open(request, timeout=self.timeout) as response:
            if response.status != 200 or response.headers.get_content_type() != "text/html":
                raise SourceError("unexpected_response")
            data = bytearray()
            while chunk := response.read1(65536):
                if time.monotonic() > deadline:
                    raise TimeoutError
                data.extend(chunk)
                if len(data) > MAX_PAGE_BYTES:
                    raise SourceError("oversized_response")
            return bytes(data)
