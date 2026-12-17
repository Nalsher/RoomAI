"""Offline-only checks for the standalone Ubuntu diagnostics."""

import json
import unittest
from unittest.mock import patch

import wb_diagnose as wb


class DiagnosisTests(unittest.TestCase):
    def test_upstream_denial_is_not_a_proven_cause(self):
        headers = (
            b"HTTP/1.1 200 OK\r\n\r\nHTTP/2 403\r\nstatus-no-id: PG-41-XC\r\n"
            b"Set-Cookie: sensitive\r\nX-Request-ID: sensitive\r\n\r\n"
        )
        result = wb.inspect_response(headers, b"")
        self.assertEqual(result["gateway_code"], "PG-41-XC")
        self.assertEqual(result["outcome"], "access_denied_unspecified")
        self.assertNotIn("sensitive", json.dumps(result))

    def test_outcomes(self):
        for status, headers, body, outcome in (
            (498, {}, b"/__wbaas/challenges/antibot", "browser_challenge"),
            (302, {"location": "/showcaptcha"}, b"", "captcha"),
            (401, {"www-authenticate": "Bearer"}, b"", "authentication_required"),
            (429, {}, b"", "rate_limited"),
            (410, {}, b"", "gone"),
            (200, {}, b'{"products":[]}', "products_json"),
            (200, {}, b'{"data":{"products":[]}}', "products_json"),
            (200, {}, b"{", "unknown_json"),
            (200, {}, b"<yml_catalog/>", "yml_candidate"),
            (200, {"content-type": "application/xml"}, b"<shop/>", "xml_candidate"),
            (200, {"content-type": "text/html"}, b"<html/>", "html"),
        ):
            with self.subTest(outcome=outcome):
                self.assertEqual(wb.classify(status, headers, body)["outcome"], outcome)

    def test_denial_stops_http_and_browser_on_that_host(self):
        for status, raw in (
            (498, b"/__wbaas/challenges/antibot"),
            (200, b"User-agent: *\nDisallow: /"),
        ):
            result = wb.classify(status, {"content-type": "text/plain"}, raw)
            with (
                patch.object(wb, "probe", return_value=(result, raw)) as probe,
                patch.object(wb, "browser") as browser,
            ):
                rows = wb.collect(True, None)
                self.assertTrue(rows["retail_home"]["outcome"].startswith("skipped_"))
                self.assertEqual([x.args[0] for x in probe.call_args_list], list(wb.URLS.values()))
                browser.assert_not_called()

    def test_offline_comparison_and_network_errors(self):
        with patch("subprocess.run") as run:
            run.return_value.returncode = 6
            result, _ = wb.probe(wb.SELLER)
            self.assertEqual(result["outcome"], "dns")
            run.assert_called_once()
            self.assertNotIn("--location", run.call_args.args[0])
            self.assertNotIn("--retry", run.call_args.args[0])
            same, delta, missing = wb.compare(
                {"a": result, "b": result, "c": result},
                {"a": result, "b": {"status": 403}},
            )
            self.assertEqual(same["comparison"], "same")
            self.assertEqual(delta["comparison"], "different")
            self.assertEqual(missing["comparison"], "missing")
