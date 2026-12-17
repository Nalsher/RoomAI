"""Shared by opt-in catalog checks only."""

from unittest import TestCase
from urllib.request import Request, build_opener

from apps.catalog.adapters.http import NoRedirects


def check_photo(case: TestCase, url: str) -> None:
    request = Request(
        url, headers={"User-Agent": "RoomAI/0.1 (+https://github.com/Nalsher/RoomAI)"}
    )
    with build_opener(NoRedirects()).open(request, timeout=10) as response:
        case.assertEqual(response.status, 200)
        case.assertEqual(response.headers.get_content_maintype(), "image")
        signature = response.read(12)
        checks = {
            "image/jpeg": signature.startswith(b"\xff\xd8\xff"),
            "image/png": signature.startswith(b"\x89PNG\r\n\x1a\n"),
            "image/webp": signature.startswith(b"RIFF") and signature[8:] == b"WEBP",
            "image/avif": signature[4:] == b"ftypavif",
        }
        case.assertTrue(checks.get(response.headers.get_content_type()))
