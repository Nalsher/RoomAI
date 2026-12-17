#!/usr/bin/env python3
"""Independent, single-shot WB checks. No cookies, authentication, retries or redirects."""

import argparse
import json
import re
import subprocess
import time
from email.parser import BytesParser
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlsplit
from urllib.robotparser import RobotFileParser

AGENT = "RoomAI/0.1 (+https://github.com/Nalsher/RoomAI)"
MAX_BYTES = 6 * 1024 * 1024
SELLER = "https://seller.wildberries.ru/instructions/ru/ru/material/wb-influence"
RETAIL = "https://www.wildberries.ru/"
# Pinned references are in docs/wildberries.md. Never iterate endpoint versions.
URLS = {
    "seller_help": SELLER,
    "retail_rules": RETAIL + "robots.txt",
    "legacy_catalog": (
        "https://catalog.wb.ru/catalog/bl_shirts/catalog?TestGroup=sim_goods_srch_infra"
        "&TestID=323&appType=1&cat=8126&curr=rub&dest=-1257786&page=1&sort=popular&spp=25"
    ),
    "text_search": "https://search.wb.ru/exactmatch/ru/common/v5/search?"
    + urlencode(
        {
            "query": "диван",
            "resultset": "catalog",
            "limit": 20,
            "dest": -1257786,
            "curr": "rub",
            "lang": "ru",
        }
    ),
}
ERRORS = {
    5: "proxy_dns",
    6: "dns",
    7: "connect",
    28: "timeout",
    35: "tls",
    56: "receive_or_tunnel",
    60: "tls_certificate",
    63: "size_limit",
}


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())


def classify(status: int, headers: dict[str, str], body: bytes) -> dict:
    """Return only aggregates. Never include a body, a request ID, a URL or a cookie."""
    result = {"status": status, "bytes": len(body)}
    code = headers.get("status-no-id", "")
    if re.fullmatch(r"[A-Z]{2,6}-[0-9]{2}-[A-Z]{2}", code):
        result["gateway_code"] = code
    mime = headers.get("content-type", "").split(";")[0].strip().lower()
    if mime in (
        "text/html",
        "text/plain",
        "application/json",
        "text/xml",
        "application/xml",
    ):
        result["mime"] = mime
    if "x-envoy-upstream-service-time" in headers:
        result["upstream_timing"] = True
    lower = body.lower()
    if b"/__wbaas/challenges/antibot" in lower or b"/__qrator/qauth.js" in lower:
        outcome = "browser_challenge"
    elif "captcha" in headers.get("location", "").lower() or b"<title>captcha" in lower:
        outcome = "captcha"
    elif status == 407:
        outcome = "proxy_auth"
    elif status == 401 and "www-authenticate" in headers:
        outcome = "authentication_required"
    elif status in (401, 403, 498):
        outcome = "access_denied_unspecified"
    elif status == 429:
        outcome = "rate_limited"
    elif status in (404, 410):
        outcome = "not_found" if status == 404 else "gone"
    elif 300 <= status < 400:
        outcome = "redirect"
    elif status != 200:
        outcome = "http_error"
    elif not body:
        outcome = "empty"
    elif mime == "application/json" or lower.lstrip().startswith((b"{", b"[")):
        try:
            root = json.loads(body)
            products = root.get("products") if isinstance(root, dict) else None
            if products is None and isinstance(root, dict) and isinstance(root.get("data"), dict):
                products = root["data"].get("products")
            if isinstance(products, list):
                outcome = "products_json"
                result["rows"] = len(products)
            else:
                outcome = "other_json"
        except (ValueError, AttributeError, RecursionError):
            outcome = "unknown_json"
    elif b"<yml_catalog" in lower:
        outcome = "yml_candidate"
    elif mime in ("application/xml", "text/xml") or lower.startswith(b"<?xml"):
        outcome = "xml_candidate"
    elif mime == "text/html":
        outcome = "html"
        result["json_ld_scripts"] = len(re.findall(rb"<script\b[^>]*application/ld\+json", lower))
    else:
        outcome = "other"
    return {**result, "outcome": outcome}


def inspect_response(headers: bytes, body: bytes) -> dict:
    # Exclude an HTTP CONNECT preamble and informational responses.
    lines = headers.replace(b"\r\n", b"\n").strip().split(b"\n\n")[-1].split(b"\n", 1)
    status = int(lines[0].split()[1])
    message = BytesParser().parsebytes(lines[1] if len(lines) > 1 else b"")
    return classify(status, {k.lower(): v for k, v in message.items()}, body)


def probe(url: str) -> tuple[dict, bytes]:
    stamp = {"at": now()}
    with TemporaryDirectory() as directory:
        hdr, body = (Path(directory) / n for n in ("headers", "body"))
        # Ignore ~/.curlrc. Do not follow redirects or use a cookie jar.
        cmd = [
            "curl",
            "-q",
            "--silent",
            "--compressed",
            "--max-time",
            "16",
            "--max-filesize",
            str(MAX_BYTES),
            "--proto",
            "=https",
            "--user-agent",
            AGENT,
            "--dump-header",
            str(hdr),
            "--output",
            str(body),
            url,
        ]
        try:
            rc = subprocess.run(cmd, timeout=20, capture_output=True, check=False).returncode
            if rc:
                return {
                    **stamp,
                    "outcome": ERRORS.get(rc, "transport_error"),
                    "curl": rc,
                }, b""
            with body.open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                return {**stamp, "outcome": "size_limit"}, b""
            return {**stamp, **inspect_response(hdr.read_bytes(), raw)}, raw
        except FileNotFoundError:
            return {**stamp, "outcome": "missing_curl_or_response"}, b""
        except subprocess.TimeoutExpired:
            return {**stamp, "outcome": "timeout"}, b""
        except (OSError, ValueError, IndexError):
            return {**stamp, "outcome": "invalid_response"}, b""


def browser(url: str, chromium: str | None) -> dict:
    """One clean context for an HTML document already accessible through HTTP."""
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        return {"outcome": "playwright_missing"}
    report = {"at": now()}
    try:
        with sync_playwright() as pw:
            app = pw.chromium.launch(headless=True, executable_path=chromium)
            report["chromium"] = app.version
            context = app.new_context(service_workers="block")
            page = context.new_page()

            def guard(route):
                request = route.request
                path = urlsplit(request.url).path.lower()
                if (
                    request.method != "GET"
                    or request.resource_type not in ("document", "script", "stylesheet")
                    or (request.is_navigation_request() and request.url != url)
                    or request.redirected_from is not None
                    or any(
                        v in path for v in ("__wbaas", "qrator", "captcha", "challenge", "/auth")
                    )
                ):
                    return route.abort()
                return route.continue_()

            page.route("**/*", guard)
            response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
            if response is None:
                return {**report, "outcome": "no_document"}
            result = classify(response.status, response.headers, response.body()[:MAX_BYTES])
            if result["outcome"] == "html":
                page.wait_for_timeout(1500)
                result["dom_json_ld"] = page.locator('script[type="application/ld+json"]').count()
                result["dom_product_links"] = page.locator('a[href*="/detail.aspx"]').count()
                result["dom_text_chars"] = len(page.locator("body").inner_text(timeout=3000))
            app.close()
            return {**report, **result}
    except Error:
        return {**report, "outcome": "browser_error"}


def collect(with_browser: bool, chromium: str | None) -> dict:
    checks = {}
    for key, url in URLS.items():
        result, raw = probe(url)
        checks[key] = result
        if key == "retail_rules":
            if (
                result.get("status") != 200
                or result.get("outcome") != "other"
                or result.get("mime") != "text/plain"
                or not raw
            ):
                checks["retail_home"] = {"outcome": "skipped_rules_unavailable"}
                continue
            rules = RobotFileParser()
            rules.parse(raw.decode("utf-8", "replace").splitlines())
            if not all(rules.can_fetch(agent, RETAIL) for agent in (AGENT, "*")):
                checks["retail_home"] = {"outcome": "skipped_rules_disallow"}
                continue
            time.sleep(2)
            result, _ = probe(RETAIL)
            checks["retail_home"] = result
            key, url = "retail_home", RETAIL
        if with_browser and key in ("seller_help", "retail_home") and result["outcome"] == "html":
            time.sleep(2)
            checks[key + "_browser"] = browser(url, chromium)
    return checks


def compare(first: dict, second: dict) -> list[dict]:
    def summary(row: dict) -> dict:
        return {
            k: row[k]
            for k in (
                "status",
                "outcome",
                "gateway_code",
                "rows",
                "dom_json_ld",
                "dom_product_links",
            )
            if k in row
        }

    rows = []
    for key in sorted(first.keys() | second.keys()):
        left, right = summary(first.get(key, {})), summary(second.get(key, {}))
        state = (
            "missing"
            if key not in first or key not in second
            else ("same" if left == right else "different")
        )
        rows.append({"test": key, "first": left, "second": right, "comparison": state})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--collect", action="store_true", help="Run the fixed set of GETs once")
    operation.add_argument("--compare", nargs=2, type=Path, help="Compare two reports offline")
    parser.add_argument("--browser", action="store_true", help="Optional Playwright DOM check")
    parser.add_argument("--chromium", help="Path to installed Chromium for Playwright")
    args = parser.parse_args()
    if args.compare:
        data = compare(
            *(json.loads(path.read_text(encoding="utf-8"))["checks"] for path in args.compare)
        )
    else:
        data = {"version": 1, "checks": collect(args.browser, args.chromium)}
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
