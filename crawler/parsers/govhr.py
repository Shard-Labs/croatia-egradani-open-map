"""DOM parser for gov.hr (Katalog usluga, Katalog informacija, article guides, notices)."""

from __future__ import annotations

import urllib.parse
from typing import Any, Dict, List

from bs4 import BeautifulSoup, Tag

from crawler.parsers.base import (
    DOC_EXTS,
    PageParser,
    clean_ws,
    extract_dom_signature,
    extract_forms,
    extract_links_and_attachments,
    extract_tables,
    url_ext,
)


def _extract_subnav(main: Tag) -> List[Dict[str, Any]]:
    subnav_groups: List[Dict[str, Any]] = []
    subnav = main.select_one("#subnav")
    if not subnav:
        return subnav_groups
    for li in subnav.select(":scope > ul > li"):
        grp_a = li.find("a", recursive=False)
        grp_name = grp_a.get_text(" ", strip=True) if grp_a else ""
        sub_links = [
            {"text": a.get_text(" ", strip=True), "href": a.get("href")}
            for a in li.select("ul li a")
            if a.get("href")
        ]
        if grp_name or sub_links:
            subnav_groups.append({"group": grp_name, "links": sub_links})
    return subnav_groups


def _extract_grid_cards(main: Tag) -> List[Dict[str, Any]]:
    cards: List[Dict[str, Any]] = []
    for item in main.select(".box_grid .item"):
        a = item.select_one("h3 a") or item.select_one("a[href]")
        p = item.select_one(".content p") or item.select_one("p")
        tg = item.select_one(".target_group")
        sl = item.select_one(".security_level")
        rm = item.select_one(".readmore a")
        date_el = item.select_one(".date, time")
        cards.append(
            {
                "title": a.get_text(" ", strip=True) if a else "",
                "href": a.get("href") if a else (rm.get("href") if rm else ""),
                "description": p.get_text(" ", strip=True) if p else "",
                "target_group": tg.get_text(" ", strip=True) if tg else None,
                "security_level": sl.get_text(" ", strip=True) if sl else None,
                "security_class": [
                    c for c in (sl.get("class") or []) if c != "security_level"
                ]
                if sl
                else [],
                "date": date_el.get_text(" ", strip=True) if date_el else None,
            }
        )
    return cards


def _extract_sidebar(main: Tag) -> Dict[str, Any]:
    sidebar: Dict[str, Any] = {
        "related_services": [],
        "external_links": [],
        "documents": [],
        "other_blocks": [],
    }
    sb = main.select_one(".sidebar")
    if not sb:
        return sidebar
    for blk in sb.select(".block"):
        bid = blk.get("id") or ""
        if bid == "utility":
            continue
        btitle_el = blk.find(["h3", "h2"])
        btitle = btitle_el.get_text(" ", strip=True) if btitle_el else ""
        links = [
            {"text": a.get_text(" ", strip=True), "href": a.get("href")}
            for a in blk.find_all("a", href=True)
        ]
        if bid == "related_services":
            sidebar["related_services"].extend(links)
        elif bid == "external":
            sidebar["external_links"].extend(links)
        elif "dokument" in btitle.lower() or any(
            url_ext(lk["href"]) in DOC_EXTS for lk in links
        ):
            sidebar["documents"].extend(links)
        else:
            sidebar["other_blocks"].append(
                {
                    "id": bid,
                    "title": btitle,
                    "links": links,
                    "text": clean_ws(blk.get_text("\n", strip=True)),
                }
            )
    return sidebar


def _classify_govhr_archetype(
    final_url: str,
    article_el: Tag | None,
    subnav_groups: List[Dict[str, Any]],
    hint_type: str,
) -> str:
    p_url = urllib.parse.urlparse(final_url)
    if "/katalog-usluga/" in p_url.path or "/catalogue-of-services/" in p_url.path:
        if any(k in p_url.query for k in ("podrucje=", "korisnici=", "sigurnost=")):
            return "gov_hr_catalog_filtered"
        if "katalog=1" in p_url.query:
            return "gov_hr_catalog_all"
        return "gov_hr_catalog_index"
    if "/obavijesti/" in p_url.path:
        return "gov_hr_notices_list"
    if article_el is not None:
        return "gov_hr_article_guide"
    if any(g["group"] == "Podteme" for g in subnav_groups):
        return "gov_hr_info_subtheme"
    if any(g["group"] == "Teme" for g in subnav_groups):
        return "gov_hr_info_theme"
    return hint_type or "gov_hr_page"


class GovHrParser(PageParser):
    """Structured parser for official gov.hr catalog, theme, notice, and guide pages."""

    name = "gov_hr"

    def can_parse(self, final_url: str) -> bool:
        host = urllib.parse.urlparse(final_url).netloc.lower()
        return host in ("gov.hr", "www.gov.hr")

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
        md = soup.find("meta", attrs={"name": "description"})
        meta_desc = md["content"].strip() if md and md.get("content") else ""

        breadcrumbs = [a.get_text(" ", strip=True) for a in main.select(".category_backlink a")]
        h1_el = main.find("h1") or main.find("h2")
        h1 = h1_el.get_text(" ", strip=True) if h1_el else page_title

        subnav_groups = _extract_subnav(main)
        grid_cards = _extract_grid_cards(main)

        article_el = main.select_one("article")
        lead_el = (article_el or main).select_one("p.lead")
        lead = lead_el.get_text(" ", strip=True) if lead_el else ""

        headings: List[Dict[str, str]] = []
        sections: List[Dict[str, str]] = []
        if article_el:
            cur_h = h1
            buf: List[str] = []
            body_container = next(
                (ch for ch in article_el.find_all(recursive=False) if ch.name == "div"),
                None,
            )
            target_container = body_container or article_el
            for el in target_container.children:
                if isinstance(el, Tag) and el.name in ("h2", "h3", "h4"):
                    if buf:
                        txt = clean_ws(" ".join(buf))
                        if txt:
                            sections.append({"heading": cur_h, "text": txt})
                        buf = []
                    cur_h = el.get_text(" ", strip=True)
                    headings.append({"level": el.name, "text": cur_h})
                else:
                    part = el.get_text(" ", strip=True) if isinstance(el, Tag) else str(el).strip()
                    if part:
                        buf.append(part)
            if buf:
                txt = clean_ws(" ".join(buf))
                if txt:
                    sections.append({"heading": cur_h, "text": txt})
            clean_text = clean_ws(article_el.get_text("\n", strip=True))
        else:
            content_node = main.select_one(".join_in") or main
            for el in content_node.find_all(["h1", "h2", "h3", "h4"]):
                headings.append({"level": el.name, "text": el.get_text(" ", strip=True)})
            clone = BeautifulSoup(str(main), "html.parser")
            for drop in clone.select(
                "#subnav, #feedback, form#form2, .share_fb, .share_tw, #utility"
            ):
                drop.decompose()
            clean_text = clean_ws(clone.get_text("\n", strip=True))

        pager = [
            {
                "text": a.get_text(" ", strip=True),
                "href": a.get("href"),
                "class": a.get("class") or [],
            }
            for a in main.select(".pager a[href]")
        ]

        outgoing_links, attachments = extract_links_and_attachments(
            main, final_url, exclude_share=True
        )

        return {
            "archetype": _classify_govhr_archetype(
                final_url, article_el, subnav_groups, hint_type
            ),
            "page_title": page_title,
            "h1": h1,
            "meta_description": meta_desc,
            "lead": lead,
            "breadcrumbs": breadcrumbs,
            "subnav_groups": subnav_groups,
            "grid_cards": grid_cards,
            "headings": headings,
            "sections": sections,
            "sidebar": _extract_sidebar(main),
            "pager": pager,
            "tables": extract_tables(main),
            "forms": extract_forms(main),
            "clean_text": clean_text,
            "outgoing_links": outgoing_links,
            "attachments": attachments,
            "dom_signature": extract_dom_signature(main),
        }
