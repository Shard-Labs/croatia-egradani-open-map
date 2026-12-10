"""Generic fallback DOM parser for linked public *.gov.hr / *.hr portal pages."""

from __future__ import annotations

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


class GenericPublicPageParser(PageParser):
    """Fallback parser for external public Croatian institution landing pages."""

    name = "generic_public"

    def can_parse(self, final_url: str) -> bool:
        return True

    def parse(
        self,
        url: str,
        final_url: str,
        html: str,
        hint_type: str = "",
    ) -> Dict[str, Any]:
        soup = BeautifulSoup(html, "html.parser")
        root = soup.find("main") or soup.find("article") or soup.body or soup
        page_title = soup.title.get_text(" ", strip=True) if soup.title else ""
        h1_el = root.find("h1") or root.find("h2")
        h1 = h1_el.get_text(" ", strip=True) if h1_el else page_title
        headings = [
            {"level": el.name, "text": el.get_text(" ", strip=True)}
            for el in root.find_all(["h1", "h2", "h3"])
        ]

        clone = BeautifulSoup(str(root), "html.parser")
        for drop in clone.select("script, style, noscript, nav, footer"):
            drop.decompose()
        clean_text = clean_ws(clone.get_text("\n", strip=True))
        outgoing_links, attachments = extract_links_and_attachments(root, final_url)

        return {
            "archetype": hint_type or "public_external_landing",
            "page_title": page_title,
            "h1": h1,
            "meta_description": "",
            "lead": "",
            "breadcrumbs": [],
            "subnav_groups": [],
            "grid_cards": [],
            "headings": headings[:40],
            "sections": [],
            "sidebar": {},
            "pager": [],
            "tables": extract_tables(root),
            "forms": extract_forms(root),
            "clean_text": clean_text[:60000],
            "outgoing_links": outgoing_links[:200],
            "attachments": attachments[:100],
            "dom_signature": extract_dom_signature(root),
        }
