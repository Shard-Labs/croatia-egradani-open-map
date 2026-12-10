"""Offline unit tests for crawler.crawl_egradani using mocked HTTP responses."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from crawler.crawl_egradani import run_crawl
from crawler.headless_chrome import CaptchaGateError, HostRateLimiter, RenderedPage

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class CrawlerOfflineTests(unittest.TestCase):
    def test_run_crawl_writes_catalog_attachments_and_skips_auth_gates(self) -> None:
        catalog_hr = (FIXTURES / "govhr_catalog.html").read_text(encoding="utf-8")
        article_html = (FIXTURES / "govhr_article.html").read_text(encoding="utf-8")
        zivotne_html = (FIXTURES / "zivotne_guide.html").read_text(encoding="utf-8")
        nias_html = (FIXTURES / "nias_gate.html").read_text(encoding="utf-8")

        catalog_en = catalog_hr.replace("Katalog usluga", "Catalogue of services")
        public_landing = (
            "<html><head><title>e-Komunikacija</title></head>"
            "<body><main><h1>e-Komunikacija</h1><p>Javna početna stranica usluge.</p></main></body></html>"
        )

        responses = {
            "https://gov.hr/hr/katalog-usluga/10?katalog=1": {
                "ok": True,
                "kind": "html",
                "status": 200,
                "final_url": "https://gov.hr/hr/katalog-usluga/10?katalog=1",
                "content_type": "text/html; charset=utf-8",
                "html": catalog_hr,
                "error": None,
            },
            "https://gov.hr/en/catalogue-of-services/10?katalog=1": {
                "ok": True,
                "kind": "html",
                "status": 200,
                "final_url": "https://gov.hr/en/catalogue-of-services/10?katalog=1",
                "content_type": "text/html; charset=utf-8",
                "html": catalog_en,
                "error": None,
            },
            "https://gov.hr/hr/katalog-usluga/10?katalog=1&podrucje=12": {
                "ok": True,
                "kind": "html",
                "status": 200,
                "final_url": "https://gov.hr/hr/katalog-usluga/10?katalog=1&podrucje=12",
                "content_type": "text/html; charset=utf-8",
                "html": catalog_hr.replace("<h1>Katalog usluga</h1>", "<h1>Pravna država i sigurnost</h1>"),
                "error": None,
            },
            "https://gov.hr/hr/katalog-usluga/10": {
                "ok": True,
                "kind": "html",
                "status": 200,
                "final_url": "https://gov.hr/hr/katalog-usluga/10",
                "content_type": "text/html; charset=utf-8",
                "html": article_html,
                "error": None,
            },
            "https://zivotne-situacije.gov.hr/zivotne-situacije/rodjenje-djeteta": {
                "ok": True,
                "kind": "html",
                "status": 200,
                "final_url": "https://zivotne-situacije.gov.hr/zivotne-situacije/rodjenje-djeteta",
                "content_type": "text/html; charset=utf-8",
                "html": zivotne_html,
                "error": None,
            },
            "https://e-komunikacija.pravosudje.hr/": {
                "ok": True,
                "kind": "html",
                "status": 200,
                "final_url": "https://e-komunikacija.pravosudje.hr/",
                "content_type": "text/html; charset=utf-8",
                "html": public_landing,
                "error": None,
            },
            "https://eputovnica.mup.hr/": {
                "ok": False,
                "kind": "auth_gate",
                "status": 302,
                "final_url": "https://nias.gov.hr/",
                "content_type": "",
                "html": "",
                "error": "redirected_to_auth:https://nias.gov.hr/",
            },
            "https://matice.gov.hr/eNovorodjence/": {
                "ok": False,
                "kind": "auth_gate",
                "status": 302,
                "final_url": "https://nias.gov.hr/",
                "content_type": "",
                "html": "",
                "error": "redirected_to_auth:https://nias.gov.hr/",
            },
            "https://portal.example.hr/secret": {
                "ok": True,
                "kind": "html",
                "status": 200,
                "final_url": "https://portal.example.hr/secret",
                "content_type": "text/html; charset=utf-8",
                "html": nias_html,
                "error": None,
            },
        }

        def fake_fetcher(url: str) -> dict:
            if url in responses:
                return responses[url]
            return {
                "ok": False,
                "kind": "http_error",
                "status": 404,
                "final_url": url,
                "content_type": "",
                "html": "",
                "error": "HTTP 404: Not Found",
            }

        seeds = [
            ("https://gov.hr/hr/katalog-usluga/10?katalog=1", "catalog_all", 0),
            ("https://gov.hr/en/catalogue-of-services/10?katalog=1", "catalog_all_en", 0),
            ("https://zivotne-situacije.gov.hr/zivotne-situacije/rodjenje-djeteta", "zivotne_guide", 0),
            ("https://portal.example.hr/secret", "external", 0),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            scrape_map = run_crawl(
                out_dir,
                delay=0.0,
                max_pages=20,
                save_raw_html=True,
                seeds=seeds,
                fetcher=fake_fetcher,
                sleep_fn=lambda _: None,
            )

            self.assertEqual(scrape_map["counts"]["catalog_services"], 2)
            self.assertEqual(scrape_map["counts"]["public_service_landings"], 1)
            self.assertEqual(scrape_map["counts"]["auth_gated_services"], 1)

            services = [
                json.loads(line)
                for line in (out_dir / "services_catalog.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            by_name = {s["name_hr"]: s for s in services}
            self.assertEqual(by_name["e-Komunikacija"]["access_status"], "public_landing")
            self.assertEqual(by_name["e-Komunikacija"]["areas_hr"], ["Pravna država i sigurnost"])
            self.assertEqual(by_name["e-Putovnica"]["access_status"], "auth_gate")

            gates = [
                json.loads(line)
                for line in (out_dir / "auth_gates.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            gate_urls = {g["url"] for g in gates}
            self.assertIn("https://eputovnica.mup.hr/", gate_urls)
            self.assertIn("https://matice.gov.hr/eNovorodjence/", gate_urls)
            self.assertIn("https://portal.example.hr/secret", gate_urls)

            attachments = [
                json.loads(line)
                for line in (out_dir / "attachments_inventory.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertGreaterEqual(len(attachments), 1)
            self.assertTrue((out_dir / "raw_html").is_dir())

    def test_render_js_refuses_gates_and_honors_rate_limiter_and_final_url(self) -> None:
        tiny_shell = "<html><body><div id='app'></div></body></html>"
        rendered_public = (
            "<html><head><title>Javna stranica</title></head>"
            "<body><main><h1>Javna stranica</h1><p>Detalji usluge.</p></main></body></html>"
        )

        def fake_fetcher(url: str) -> dict:
            return {
                "ok": True,
                "kind": "html",
                "status": 200,
                "final_url": url,
                "content_type": "text/html; charset=utf-8",
                "html": tiny_shell,
                "error": None,
            }

        seen_limiters = []

        def fake_renderer(url: str, *, rate_limiter=None) -> RenderedPage:
            seen_limiters.append(rate_limiter)
            if "captcha" in url:
                raise CaptchaGateError("CAPTCHA challenge detected")
            return RenderedPage(
                url=url,
                final_url="https://portal.example.hr/public-final",
                html=rendered_public,
                backend="chrome_cli",
            )

        sleeps = []
        seeds = [
            ("https://portal.example.hr/captcha-shell", "external", 0),
            ("https://portal.example.hr/public-shell", "external", 0),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            scrape_map = run_crawl(
                out_dir,
                delay=0.5,
                max_pages=10,
                skip_external=True,
                render_js=True,
                save_raw_html=False,
                seeds=seeds,
                fetcher=fake_fetcher,
                renderer=fake_renderer,
                sleep_fn=sleeps.append,
            )

            self.assertEqual(scrape_map["counts"]["pages_crawled"], 1)
            self.assertEqual(scrape_map["counts"]["auth_gates_skipped"], 1)
            self.assertTrue(all(isinstance(rl, HostRateLimiter) for rl in seen_limiters))
            self.assertGreaterEqual(len(sleeps), 1)
            pages = [
                json.loads(line)
                for line in (out_dir / "pages.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(pages[0]["final_url"], "https://portal.example.hr/public-final")
            gates = [
                json.loads(line)
                for line in (out_dir / "auth_gates.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertIn("js_gate_refused:CaptchaGateError", gates[0]["reason"])


if __name__ == "__main__":
    unittest.main()
