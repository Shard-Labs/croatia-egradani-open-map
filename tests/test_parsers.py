"""Offline unit tests for URL normalization, DOM parsers, and dataset integrity."""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from bs4 import BeautifulSoup

import crawler.parsers as parser_registry
from crawler.parsers import (
    GenericPublicPageParser,
    GovHrParser,
    PageParser,
    ZivotneSituacijeParser,
    get_parser,
    parse_public_page,
    register_parser,
)
from crawler.parsers.base import (
    detect_auth_or_captcha_html,
    is_auth_url,
    normalize_url,
    parse_security_code,
    url_ext,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
DATA_DIR = REPO_ROOT / "data"


class UrlAndGateDetectionTests(unittest.TestCase):
    def test_normalize_url_canonicalizes_govhr_and_strips_tracking(self) -> None:
        self.assertEqual(
            normalize_url("http://www.gov.hr/hr/katalog-usluga/10?katalog=1&utm_source=x"),
            "https://gov.hr/hr/katalog-usluga/10?katalog=1",
        )
        self.assertEqual(
            normalize_url("https://example.hr/page?utm_medium=social&id=5"),
            "https://example.hr/page?id=5",
        )
        self.assertIsNone(normalize_url("mailto:info@gov.hr"))
        self.assertIsNone(normalize_url("http://https:/udruge.gov.hr/doc.pdf"))
        self.assertIsNone(normalize_url("https://gov.hr/hr/rezultati-pretrazivanja/24?q=test"))
        self.assertIsNone(normalize_url("https://gov.hr/en/something-else/12"))

    def test_is_auth_url_detects_nias_and_saml(self) -> None:
        self.assertTrue(is_auth_url("https://nias.gov.hr/Authentication/Step2"))
        self.assertTrue(is_auth_url("https://visokoobrazovanje.hr/saml2/authenticate/NIAS"))
        self.assertTrue(is_auth_url("https://e-portal.jastrebarsko.hr/login/nias"))
        self.assertTrue(is_auth_url("https://e-komunikacija.pravosudje.hr/api/nias/send-authentication-request"))
        self.assertTrue(is_auth_url("https://e-pristojbe.gov.hr/nias"))
        self.assertTrue(is_auth_url("https://e-usluge.mirovinsko.hr/r/nias_sso"))
        self.assertTrue(is_auth_url("https://ssl.mirovinsko.hr/nias.aspx"))
        self.assertTrue(is_auth_url("https://e-rgfi.fina.hr/FinCollect/auth/?auth-commence=true"))
        self.assertFalse(is_auth_url("https://gov.hr/hr/katalog-usluga/10?katalog=1"))

    def test_url_ext_and_security_code(self) -> None:
        self.assertEqual(url_ext("https://gov.hr/UserDocsImages/doc.PDF"), ".pdf")
        self.assertEqual(url_ext("https://gov.hr/hr/katalog-usluga/10"), "")
        self.assertEqual(parse_security_code("Razina sigurnosti: (3) visoka", []), 3)
        self.assertEqual(parse_security_code(None, ["significant"]), 2)
        self.assertEqual(parse_security_code(None, ["low"]), 1)

    def test_detect_auth_and_captcha_gates(self) -> None:
        nias_html = (FIXTURES / "nias_gate.html").read_text(encoding="utf-8")
        soup = BeautifulSoup(nias_html, "html.parser")
        self.assertEqual(
            detect_auth_or_captcha_html(soup, "https://example.hr/"),
            "auth_title:nias - nacionalni identifikacijski i autentifikacijski sustav",
        )

        captcha_only = "<html><head><title>Check</title></head><body><div class='cf-turnstile' data-sitekey='1x000'></div></body></html>"
        self.assertEqual(
            detect_auth_or_captcha_html(BeautifulSoup(captcha_only, "html.parser"), "https://example.hr/"),
            "captcha_challenge",
        )

        saml_autosubmit = (
            "<html><head><title>Molimo pričekajte...</title></head><body>"
            "<form method='post' action='https://nias.gov.hr/sso-http'>"
            "<input type='hidden' name='SAMLRequest' value='abc'/></form></body></html>"
        )
        self.assertEqual(
            detect_auth_or_captcha_html(BeautifulSoup(saml_autosubmit, "html.parser"), "https://rdp.gov.hr/"),
            "saml_autosubmit_gate",
        )

        # Public gov.hr articles mentioning NIAS in the title must NOT trigger auth_title
        govhr_nias_news = (
            "<html><head><title>Uključivanje vjerodajnica u NIAS - gov.hr</title></head>"
            "<body><main><article><h1>Vijest o NIAS-u</h1></article></main></body></html>"
        )
        self.assertIsNone(
            detect_auth_or_captcha_html(BeautifulSoup(govhr_nias_news, "html.parser"), "https://gov.hr/hr/nias-vijest/2380")
        )

        # gov.hr articles include invisible enterprise recaptcha on feedback forms; <article> pages stay public
        article_html = (FIXTURES / "govhr_article.html").read_text(encoding="utf-8")
        self.assertIsNone(
            detect_auth_or_captcha_html(BeautifulSoup(article_html, "html.parser"), "https://gov.hr/hr/e-putovnica/100")
        )


class ParserTests(unittest.TestCase):
    def test_govhr_catalog_parser(self) -> None:
        html = (FIXTURES / "govhr_catalog.html").read_text(encoding="utf-8")
        url = "https://gov.hr/hr/katalog-usluga/10?katalog=1"
        self.assertIsInstance(get_parser(url), GovHrParser)
        parsed = parse_public_page(url, url, html)
        self.assertEqual(parsed["archetype"], "gov_hr_catalog_all")
        self.assertEqual(parsed["h1"], "Katalog usluga")
        self.assertEqual(len(parsed["grid_cards"]), 2)
        self.assertEqual(parsed["grid_cards"][0]["title"], "e-Komunikacija")
        self.assertIn("high", parsed["grid_cards"][0]["security_class"])
        self.assertEqual(len(parsed["subnav_groups"]), 1)

    def test_govhr_article_parser_extracts_sections_tables_sidebar_and_attachments(self) -> None:
        html = (FIXTURES / "govhr_article.html").read_text(encoding="utf-8")
        url = "https://gov.hr/hr/e-putovnica/100"
        parsed = parse_public_page(url, url, html)
        self.assertEqual(parsed["archetype"], "gov_hr_article_guide")
        self.assertEqual(parsed["h1"], "e-Putovnica")
        self.assertEqual(parsed["breadcrumbs"], ["Katalog informacija", "Dokumenti"])
        self.assertEqual(len(parsed["sections"]), 3)
        self.assertEqual(len(parsed["tables"]), 1)
        self.assertEqual(parsed["tables"][0]["rows"][1], ["Redovni postupak", "42,47 EUR"])
        self.assertEqual(len(parsed["sidebar"]["related_services"]), 1)
        self.assertEqual(len(parsed["sidebar"]["external_links"]), 1)
        self.assertEqual(len(parsed["sidebar"]["documents"]), 1)
        att_urls = {a["url"] for a in parsed["attachments"]}
        self.assertIn("https://gov.hr/UserDocsImages/upute/putovnica-upute.pdf", att_urls)
        self.assertIn("https://gov.hr/UserDocsImages/obrasci/zahtjev.docx", att_urls)
        # Share links must be excluded from outgoing_links
        out_urls = {o["url"] for o in parsed["outgoing_links"]}
        self.assertFalse(any("facebook.com/sharer" in u for u in out_urls))

    def test_zivotne_situacije_parser(self) -> None:
        html = (FIXTURES / "zivotne_guide.html").read_text(encoding="utf-8")
        url = "https://zivotne-situacije.gov.hr/zivotne-situacije/rodjenje-djeteta"
        self.assertIsInstance(get_parser(url), ZivotneSituacijeParser)
        parsed = parse_public_page(url, url, html)
        self.assertEqual(parsed["archetype"], "zivotne_guide")
        self.assertEqual(parsed["h1"], "Rođenje djeteta")
        self.assertEqual(parsed["breadcrumbs"], ["Naslovnica", "Obitelj"])
        self.assertEqual(len(parsed["attachments"]), 1)

    def test_generic_fallback_and_custom_parser_registry(self) -> None:
        url = "https://custom-portal.gov.hr/info"
        self.assertIsInstance(get_parser(url), GenericPublicPageParser)

        class CustomPortalParser(PageParser):
            name = "custom_portal"

            def can_parse(self, final_url: str) -> bool:
                return "custom-portal.gov.hr" in final_url

            def parse(self, url: str, final_url: str, html: str, hint_type: str = "") -> dict:
                return {"archetype": "custom_portal_page", "h1": "Custom"}

        original = list(parser_registry._PARSERS)
        try:
            register_parser(CustomPortalParser())
            self.assertEqual(get_parser(url).name, "custom_portal")
            parsed = parse_public_page(url, url, "<html></html>")
            self.assertEqual(parsed["archetype"], "custom_portal_page")
        finally:
            parser_registry._PARSERS[:] = original


class DatasetIntegrityTests(unittest.TestCase):
    def test_data_files_match_documented_counts_and_schemas(self) -> None:
        scrape_map = json.loads((DATA_DIR / "scrape_map.json").read_text(encoding="utf-8"))
        self.assertEqual(
            set(scrape_map["counts"].keys()),
            {
                "pages_crawled",
                "catalog_services",
                "catalog_services_en_matched",
                "public_service_landings",
                "auth_gated_services",
                "govhr_pages",
                "zivotne_pages",
                "external_public_pages",
                "attachments_discovered",
                "auth_gates_skipped",
                "errors",
                "total_snapshot_mb",
            },
        )
        self.assertEqual(scrape_map["counts"]["pages_crawled"], 2188)
        self.assertEqual(scrape_map["counts"]["catalog_services"], 124)
        self.assertEqual(scrape_map["counts"]["auth_gated_services"], 83)
        self.assertEqual(scrape_map["counts"]["public_service_landings"], 38)
        self.assertEqual(scrape_map["counts"]["attachments_discovered"], 2406)
        self.assertEqual(scrape_map["counts"]["auth_gates_skipped"], 150)

        services = [
            json.loads(line)
            for line in (DATA_DIR / "services_catalog.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(services), 124)
        self.assertEqual(sum(1 for s in services if s["access_status"] == "auth_gate"), 83)
        self.assertEqual(sum(1 for s in services if s["access_status"] == "public_landing"), 38)

        attachments = [
            json.loads(line)
            for line in (DATA_DIR / "attachments_inventory.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(attachments), 2406)
        for att in attachments:
            self.assertIsNotNone(normalize_url(att["url"]), f"Malformed attachment URL: {att['url']}")

        gates = [
            json.loads(line)
            for line in (DATA_DIR / "auth_gates.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(len(gates), 150)


if __name__ == "__main__":
    unittest.main()
