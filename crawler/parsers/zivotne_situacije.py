"""DOM parser for zivotne-situacije.gov.hr public life-event guides."""

from __future__ import annotations

import urllib.parse
from typing import Any, Dict

from bs4 import BeautifulSoup

from crawler.parsers.base import (
    PageParser,
    clean_ws,
    extract_dom_signature,
    extract_forms,
    extract_links_and_attachments,
    extract_tables,
)


class ZivotneSituacijeParser(PageParser):
    """Structured parser for zivotne-situacije.gov.hr index, category, and guide pages."""

    name = "zivotne_situacije"

    def can_parse(self, final_url: str) -> bool:
        host = urllib.parse.urlparse(final_url).netloc.lower()
        return host == "zivotne-situacije.gov.hr"

    def parse(
        self,
        url: str,
        final_url: str,
        html: str,
        hint_type: str = "",
    ) -> Dict[str, Any]:
        soup = BeautifulSoup(html, "html.parser")
        main = soup.find("main") or soup.body or soup
        page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
        h1_el = main.find("h1")
        h1 = h1_el.get_text(" ", strip=True) if h1_el else page_title

        breadcrumbs = [
            a.get_text(" ", strip=True)
            for a in main.select(
                "nav[aria-label*=breadcrumb i] a, .breadcrumb a, .breadcrumbs a"
            )
        ]
        headings = [
            {"level": el.name, "text": el.get_text(" ", strip=True)}
            for el in main.find_all(["h1", "h2", "h3", "h4"])
        ]
        clean_text = clean_ws(main.get_text("\n", strip=True))
        outgoing_links, attachments = extract_links_and_attachments(main, final_url)

        path = urllib.parse.urlparse(final_url).path
        if "/kategorija/" in path:
            archetype = "zivotne_category"
        elif path.rstrip("/") in ("", "/zivotne-situacije"):
            archetype = "zivotne_index"
        else:
            archetype = "zivotne_guide"

        return {
            "archetype": archetype,
            "page_title": page_title,
            "h1": h1,
            "meta_description": "",
            "lead": "",
            "breadcrumbs": breadcrumbs,
            "subnav_groups": [],
            "grid_cards": [],
            "headings": headings,
            "sections": [],
            "sidebar": {},
            "pager": [],
            "tables": extract_tables(main),
            "forms": extract_forms(main),
            "clean_text": clean_text,
            "outgoing_links": outgoing_links,
            "attachments": attachments,
            "dom_signature": extract_dom_signature(main),
        }
