"""One disposable anonymous browser context per public Market read."""

import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from ...contracts import SourceAccessError

EXTRACT = Path(__file__).with_name("extract.js").read_text()
HOST = "market.yandex.ru"
ORIGIN = f"https://{HOST}"
logger = logging.getLogger(__name__)


def check_access(url: str, title: str, status: int, challenge: bool = False) -> None:
    parts = urlsplit(url)
    if (
        challenge
        or "captcha" in parts.path.lower()
        or re.search("не робот|captcha", title, re.IGNORECASE)
    ):
        raise SourceAccessError("captcha")
    if (
        status in (401, 403, 407, 429, 451)
        or parts.hostname != HOST
        or parts.path.startswith("/auth")
        or re.search("доступ ограничен|access denied", title, re.IGNORECASE)
    ):
        raise SourceAccessError("access_denied")
    if status >= 400:
        raise ValueError("Unexpected Market response")


def read_page(url: str, *, card: bool) -> dict:
    from playwright.sync_api import TimeoutError as BrowserTimeout
    from playwright.sync_api import sync_playwright

    def restrict(route):
        req = route.request
        parts = urlsplit(req.url)
        document = req.resource_type == "document"
        allowed = (
            (parts.netloc == HOST and (parts.path == "/search" or parts.path.startswith("/card/")))
            if document
            else (
                parts.hostname in (HOST, "yastatic.net", "avatars.mds.yandex.net")
                and req.resource_type in ("script", "stylesheet", "image", "font")
            )
        )
        if req.method == "GET" and parts.scheme == "https" and allowed:
            route.continue_()
        else:
            route.abort()

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE_PATH"))
            page = browser.new_page(locale="ru-RU", service_workers="block")
            page.route("**/*", restrict)
            response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
            if response is None:
                raise ValueError("Missing Market response")
            logger.info("Market %s HTTP %d", "card" if card else "search", response.status)

            def verify() -> None:
                check_access(
                    page.url,
                    page.title(),
                    response.status,
                    bool(
                        page.locator(
                            'form[action*="captcha"], .CheckboxCaptcha, #captcha-container'
                        ).count()
                    ),
                )

            verify()
            selector = (
                'script[type="application/ld+json"]' if card else 'a[data-auto="snippet-link"]'
            )
            try:
                page.wait_for_selector(selector, state="attached", timeout=5000)
            except BrowserTimeout:
                pass  # May be a real empty result, challenge or markup change.
            verify()
            data = page.evaluate(EXTRACT, {"card": card, "limit": 16})
            if not data["rows"] and not data.get("empty"):
                raise ValueError("Market markup not recognized")
            return data
    except BrowserTimeout:
        raise TimeoutError from None
