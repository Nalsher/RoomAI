import logging
import time
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from apps.catalog.contracts import SourceError

from .normalize import https_url

logger = logging.getLogger(__name__)
MAX_PAGE_BYTES = 6 * 1024 * 1024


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
            try:
                return self._read(request)
            except HTTPError as exc:
                exc.close()
                error = SourceError(f"http_{exc.code}")
                if exc.code not in (502, 503, 504) or (
                    exc.headers and exc.headers.get("Retry-After")
                ):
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
