#!/usr/bin/env python3
"""Recursive public crawler & DOM mapper for gov.hr / e-Građani / zivotne-situacije.gov.hr.

Privacy & politeness guarantees:
  - 100% PUBLIC pages only (stateless requests, zero auth, zero NIAS login, zero CAPTCHA bypass)
  - Polite per-host rate limiting (0.35s default per host)
  - Outputs JSONL catalogs, scrape_map.json, and optional gzipped raw HTML snapshots
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
import gzip
import json
from pathlib import Path
import ssl
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import urllib.error
import urllib.parse
import urllib.request
import re

from bs4 import BeautifulSoup

from crawler.headless_chrome import GateRefusalError, render_public_page
from crawler.parsers import parse_public_page
from crawler.parsers.base import (
    AUTH_HOST_MARKERS,
    AUTH_PATH_MARKERS,
    BINARY_EXTS,
    SKIP_EXTERNAL_HOSTS,
    detect_auth_or_captcha_html,
    is_auth_url,
    normalize_url,
    parse_security_code,
    sha256_text,
    url_ext,
)

USER_AGENT = (
    "Mozilla/5.0 (compatible; croatia-egradani-open-map/1.0; "
    "+https://github.com/Shard-Labs/croatia-egradani-open-map)"
)

SEEDS: List[Tuple[str, str, int]] = [
    ("https://gov.hr/hr/katalog-usluga/10", "catalog_index", 0),
    ("https://gov.hr/hr/katalog-usluga/10?katalog=1", "catalog_all", 0),
    ("https://gov.hr/en/catalogue-of-services/10?katalog=1", "catalog_all_en", 0),
    ("https://gov.hr/hr/katalog-informacija/12", "info_themes", 0),
    ("https://gov.hr/hr/postanite-e-gradjanin/2090", "special_portal", 0),
    ("https://gov.hr/hr/stranci-u-hrvatskoj-14/14", "special_portal", 0),
    ("https://gov.hr/hr/hrvati-izvan-hrvatske-16/16", "special_portal", 0),
    ("https://gov.hr/hr/e-vlada/18", "special_portal", 0),
    ("https://gov.hr/hr/pomoc/22", "special_portal", 0),
    ("https://gov.hr/hr/obavijesti/20", "notices_list", 0),
    ("https://zivotne-situacije.gov.hr/", "zivotne_index", 0),
    ("https://zivotne-situacije.gov.hr/zivotne-situacije", "zivotne_index", 0),
]


def fetch_url(url: str, timeout: int = 20) -> Dict[str, Any]:
    """Perform a stateless HTTP GET for a strictly public URL."""
    if is_auth_url(url):
        return {
            "ok": False,
            "kind": "auth_gate",
            "status": None,
            "final_url": url,
            "content_type": "",
            "html": "",
            "error": "pre_filtered_auth_url",
        }
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "hr-HR,hr;q=0.9,en;q=0.5",
        },
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            final_url = resp.geturl()
            status = getattr(resp, "status", 200)
            ct = (resp.headers.get("Content-Type") or "").lower()
            if is_auth_url(final_url):
                return {
                    "ok": False,
                    "kind": "auth_gate",
                    "status": status,
                    "final_url": final_url,
                    "content_type": ct,
                    "html": "",
                    "error": f"redirected_to_auth:{final_url}",
                }
            if "html" not in ct and "xml" not in ct and "text" not in ct:
                return {
                    "ok": False,
                    "kind": "non_html",
                    "status": status,
                    "final_url": final_url,
                    "content_type": ct,
                    "html": "",
                    "error": f"non_html_content_type:{ct}",
                }
            raw = resp.read(2_500_000)
            charset = "utf-8"
            m = re.search(r"charset=([^\s;\"']+)", ct)
            if m:
                charset = m.group(1).strip()
            try:
                html = raw.decode(charset, errors="replace")
            except LookupError:
                html = raw.decode("utf-8", errors="replace")
            return {
                "ok": True,
                "kind": "html",
                "status": status,
                "final_url": final_url,
                "content_type": ct,
                "html": html,
                "error": None,
            }
    except urllib.error.HTTPError as e:
        return {
            "ok": False,
            "kind": "http_error",
            "status": e.code,
            "final_url": getattr(e, "url", url) or url,
            "content_type": "",
            "html": "",
            "error": f"HTTP {e.code}: {e.reason}",
        }
    except Exception as e:
        err_s = str(e)
        kind = (
            "auth_gate"
            if "SSLV3_ALERT_HANDSHAKE_FAILURE" in err_s or "CERTIFICATE" in err_s.upper()
            else "error"
        )
        return {
            "ok": False,
            "kind": kind,
            "status": None,
            "final_url": url,
            "content_type": "",
            "html": "",
            "error": err_s[:300],
        }


def _write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _extract_catalog_card(card: Dict[str, Any]) -> Dict[str, Any]:
    tg_raw = (card.get("target_group") or "").replace("Korisnici:", "").strip()
    sec_code = parse_security_code(
        card.get("security_level"), card.get("security_class", [])
    )
    return {
        "name_hr": card["title"],
        "description_hr": card["description"],
        "target_groups_hr": [x.strip() for x in tg_raw.split(",") if x.strip()],
        "security_level_code": sec_code,
        "security_level_label": (card.get("security_level") or "")
        .replace("Razina sigurnosti:", "")
        .strip(),
    }


def run_crawl(
    out_dir: Path,
    *,
    delay: float = 0.35,
    max_pages: int = 3000,
    skip_external: bool = False,
    render_js: bool = False,
    save_raw_html: bool = True,
    seeds: Optional[List[Tuple[str, str, int]]] = None,
    fetcher: Callable[[str], Dict[str, Any]] = fetch_url,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Dict[str, Any]:
    """Run a polite, strictly public crawl and write catalog/DOM artifacts to out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = out_dir / "raw_html"
    if save_raw_html:
        raw_dir.mkdir(parents=True, exist_ok=True)

    queue: deque[Tuple[str, str, int, str]] = deque()
    seen: Set[str] = set()
    for u, htype, depth in (seeds if seeds is not None else SEEDS):
        nu = normalize_url(u)
        if nu and nu not in seen:
            seen.add(nu)
            queue.append((nu, htype, depth, "seed"))

    host_last_ts: Dict[str, float] = defaultdict(float)
    pages_records: List[Dict[str, Any]] = []
    attachments_seen: Dict[str, Dict[str, Any]] = {}
    auth_gates_seen: Dict[str, Dict[str, Any]] = {}
    errors_seen: List[Dict[str, Any]] = []

    catalog_services_hr: Dict[str, Dict[str, Any]] = {}
    catalog_services_en: Dict[str, Dict[str, Any]] = {}
    service_areas: Dict[str, Set[str]] = defaultdict(set)
    service_backlinks: Dict[str, Set[str]] = defaultdict(set)

    archetype_counts: Counter[str] = Counter()
    govhr_classes: Counter[str] = Counter()
    govhr_ids: Counter[str] = Counter()
    zivotne_classes: Counter[str] = Counter()
    zivotne_ids: Counter[str] = Counter()
    domain_stats: Dict[str, Counter[str]] = defaultdict(Counter)
    form_signatures: Dict[str, Dict[str, Any]] = {}
    queued_external: Set[str] = set()

    def respect_rate_limit(target_url: str) -> None:
        host = urllib.parse.urlparse(target_url).netloc.lower()
        last = host_last_ts.get(host, 0.0)
        if last > 0:
            wait_s = delay - (time.monotonic() - last)
            if wait_s > 0:
                sleep_fn(wait_s)
        host_last_ts[host] = time.monotonic()

    def enqueue(raw_u: str, base_u: str, htype: str, depth: int, discovered_from: str) -> None:
        nu = normalize_url(raw_u, base_u)
        if not nu or nu in seen or url_ext(nu) in BINARY_EXTS:
            return
        host = urllib.parse.urlparse(nu).netloc.lower()
        if host in SKIP_EXTERNAL_HOSTS:
            return
        if is_auth_url(nu):
            if nu not in auth_gates_seen:
                auth_gates_seen[nu] = {
                    "url": nu,
                    "final_url": nu,
                    "reason": "pre_filtered_auth_url",
                    "discovered_from": discovered_from,
                }
            return
        seen.add(nu)
        queue.append((nu, htype, depth, discovered_from))

    def maybe_render_js(url_to_render: str, html: str) -> str:
        if not render_js or len(html.strip()) >= 400:
            return html
        try:
            rendered = render_public_page(url_to_render)
            return rendered.html or html
        except (GateRefusalError, FileNotFoundError, ImportError):
            return html

    while queue and len(pages_records) < max_pages:
        url, hint_type, depth, discovered_from = queue.popleft()
        host = urllib.parse.urlparse(url).netloc.lower()
        respect_rate_limit(url)

        res = fetcher(url)
        domain_stats[host][res["kind"]] += 1

        if not res["ok"]:
            if res["kind"] == "auth_gate":
                auth_gates_seen[url] = {
                    "url": url,
                    "final_url": res["final_url"],
                    "reason": res["error"],
                    "discovered_from": discovered_from,
                }
            elif res["kind"] != "non_html":
                errors_seen.append(
                    {
                        "url": url,
                        "final_url": res["final_url"],
                        "status": res["status"],
                        "error": res["error"],
                        "discovered_from": discovered_from,
                    }
                )
            continue

        final_url = normalize_url(res["final_url"]) or res["final_url"]
        html = maybe_render_js(final_url, res["html"])
        soup_check = BeautifulSoup(html, "html.parser")
        gate_reason = detect_auth_or_captcha_html(soup_check, final_url)
        if gate_reason:
            domain_stats[host]["auth_or_captcha_gate"] += 1
            auth_gates_seen[url] = {
                "url": url,
                "final_url": final_url,
                "reason": gate_reason,
                "discovered_from": discovered_from,
            }
            continue

        raw_gz_rel = None
        if save_raw_html:
            gz_path = raw_dir / f"{sha256_text(final_url)}.html.gz"
            with gzip.open(gz_path, "wt", encoding="utf-8") as gf:
                gf.write(html)
            raw_gz_rel = str(gz_path.relative_to(out_dir))

        final_host = urllib.parse.urlparse(final_url).netloc.lower()
        parsed = parse_public_page(url, final_url, html, hint_type=hint_type)
        if final_host == "gov.hr":
            govhr_classes.update(parsed["dom_signature"]["classes"])
            govhr_ids.update(parsed["dom_signature"]["ids"])
        elif final_host == "zivotne-situacije.gov.hr":
            zivotne_classes.update(parsed["dom_signature"]["classes"])
            zivotne_ids.update(parsed["dom_signature"]["ids"])

        archetype_counts[parsed["archetype"]] += 1

        for fm in parsed["forms"]:
            sig_key = f"{final_host}:{fm.get('id') or fm.get('name') or fm.get('action')}"
            if sig_key not in form_signatures:
                form_signatures[sig_key] = {"host": final_host, "example_url": final_url, **fm}

        for att in parsed["attachments"]:
            au = att["url"]
            if au not in attachments_seen:
                attachments_seen[au] = {
                    "url": au,
                    "ext": att["ext"],
                    "anchor_text": att["text"],
                    "source_pages": [final_url],
                }
            elif final_url not in attachments_seen[au]["source_pages"]:
                attachments_seen[au]["source_pages"].append(final_url)

        p_final = urllib.parse.urlparse(final_url)
        if final_host == "gov.hr" and "/katalog-usluga/" in p_final.path:
            qs = urllib.parse.parse_qs(p_final.query)
            if "katalog" in qs and not any(k in qs for k in ("podrucje", "korisnici", "sigurnost")):
                for card in parsed["grid_cards"]:
                    su = normalize_url(card["href"], final_url)
                    if su:
                        catalog_services_hr[su] = {"url": su, **_extract_catalog_card(card)}
            elif "podrucje" in qs:
                area_name = parsed["h1"]
                if not area_name or area_name == "Katalog usluga":
                    h2s = [h["text"] for h in parsed["headings"] if h["level"] == "h2"]
                    area_name = h2s[0] if h2s else f"podrucje={qs['podrucje'][0]}"
                for card in parsed["grid_cards"]:
                    su = normalize_url(card["href"], final_url)
                    if su:
                        service_areas[su].add(area_name)
                        if su not in catalog_services_hr:
                            catalog_services_hr[su] = {"url": su, **_extract_catalog_card(card)}
        elif final_host == "gov.hr" and "/catalogue-of-services/" in p_final.path:
            for card in parsed["grid_cards"]:
                su = normalize_url(card["href"], final_url)
                if su:
                    catalog_services_en[su] = {
                        "name_en": card["title"],
                        "description_en": card["description"],
                    }

        if final_host == "gov.hr" and parsed.get("sidebar", {}).get("related_services"):
            for rs in parsed["sidebar"]["related_services"]:
                su = normalize_url(rs["href"], final_url)
                if su:
                    service_backlinks[su].add(final_url)

        pages_records.append(
            {
                "url": url,
                "final_url": final_url,
                "domain": final_host,
                "archetype": parsed["archetype"],
                "depth": depth,
                "discovered_from": discovered_from,
                "http_status": res["status"],
                "sha256": sha256_text(html),
                "raw_html_gz": raw_gz_rel,
                "page_title": parsed["page_title"],
                "h1": parsed["h1"],
                "meta_description": parsed["meta_description"],
                "lead": parsed["lead"],
                "breadcrumbs": parsed["breadcrumbs"],
                "headings": parsed["headings"],
                "sections": parsed["sections"],
                "grid_cards": parsed["grid_cards"],
                "sidebar": parsed["sidebar"],
                "tables": parsed["tables"],
                "forms": parsed["forms"],
                "clean_text": parsed["clean_text"],
                "clean_text_chars": len(parsed["clean_text"]),
                "outgoing_links_count": len(parsed["outgoing_links"]),
                "attachments_count": len(parsed["attachments"]),
            }
        )

        if final_host == "gov.hr" and depth < 7:
            for g in parsed["subnav_groups"]:
                for lk in g["links"]:
                    enqueue(lk["href"], final_url, "", depth + 1, final_url)
            for p_lk in parsed["pager"]:
                enqueue(p_lk["href"], final_url, "notices_list", depth + 1, final_url)
            for lk in parsed["outgoing_links"]:
                lu = lk["url"]
                lhost = urllib.parse.urlparse(lu).netloc.lower()
                if lhost == "gov.hr":
                    enqueue(lu, final_url, "", depth + 1, final_url)
                elif not skip_external and lu not in queued_external:
                    if lhost.endswith(".gov.hr") or lhost.endswith(".hr"):
                        queued_external.add(lu)
                        enqueue(lu, final_url, "linked_official_page", depth + 1, final_url)
        elif final_host == "zivotne-situacije.gov.hr" and depth < 6:
            for lk in parsed["outgoing_links"]:
                lu = lk["url"]
                lhost = urllib.parse.urlparse(lu).netloc.lower()
                if lhost == "zivotne-situacije.gov.hr":
                    enqueue(lu, final_url, "", depth + 1, final_url)
                elif not skip_external and lu not in queued_external:
                    if lhost.endswith(".gov.hr") or lhost.endswith(".hr"):
                        queued_external.add(lu)
                        enqueue(lu, final_url, "linked_official_page", depth + 1, final_url)

    # Probe every catalog service URL once to classify public landing vs NIAS auth gate.
    if not skip_external:
        for su in list(catalog_services_hr.keys()):
            if su in seen or su in auth_gates_seen or len(pages_records) >= max_pages:
                continue
            host = urllib.parse.urlparse(su).netloc.lower()
            respect_rate_limit(su)
            res = fetcher(su)
            domain_stats[host][res["kind"]] += 1
            if res["ok"]:
                final_url = normalize_url(res["final_url"]) or res["final_url"]
                html = maybe_render_js(final_url, res["html"])
                gate_reason = detect_auth_or_captcha_html(
                    BeautifulSoup(html, "html.parser"), final_url
                )
                if gate_reason:
                    auth_gates_seen[su] = {
                        "url": su,
                        "final_url": final_url,
                        "reason": gate_reason,
                        "discovered_from": "catalog",
                    }
                    continue
                parsed = parse_public_page(
                    su, final_url, html, hint_type="service_public_landing"
                )
                raw_gz_rel = None
                if save_raw_html:
                    gz_path = raw_dir / f"{sha256_text(final_url)}.html.gz"
                    with gzip.open(gz_path, "wt", encoding="utf-8") as gf:
                        gf.write(html)
                    raw_gz_rel = str(gz_path.relative_to(out_dir))
                pages_records.append(
                    {
                        "url": su,
                        "final_url": final_url,
                        "domain": urllib.parse.urlparse(final_url).netloc.lower(),
                        "archetype": "service_public_landing",
                        "depth": 1,
                        "discovered_from": "catalog",
                        "http_status": res["status"],
                        "sha256": sha256_text(html),
                        "raw_html_gz": raw_gz_rel,
                        "page_title": parsed["page_title"],
                        "h1": parsed["h1"],
                        "meta_description": parsed["meta_description"],
                        "lead": parsed["lead"],
                        "breadcrumbs": parsed["breadcrumbs"],
                        "headings": parsed["headings"],
                        "sections": parsed["sections"],
                        "grid_cards": parsed["grid_cards"],
                        "sidebar": parsed["sidebar"],
                        "tables": parsed["tables"],
                        "forms": parsed["forms"],
                        "clean_text": parsed["clean_text"],
                        "clean_text_chars": len(parsed["clean_text"]),
                        "outgoing_links_count": len(parsed["outgoing_links"]),
                        "attachments_count": len(parsed["attachments"]),
                    }
                )
                archetype_counts["service_public_landing"] += 1
            elif res["kind"] == "auth_gate":
                auth_gates_seen[su] = {
                    "url": su,
                    "final_url": res["final_url"],
                    "reason": res["error"],
                    "discovered_from": "catalog",
                }
            else:
                errors_seen.append(
                    {
                        "url": su,
                        "final_url": res["final_url"],
                        "status": res["status"],
                        "error": res["error"],
                        "discovered_from": "catalog",
                    }
                )

    page_by_url: Dict[str, Dict[str, Any]] = {}
    for p in pages_records:
        page_by_url[p["url"]] = p
        page_by_url[p["final_url"]] = p

    services_out: List[Dict[str, Any]] = []
    for idx, (su, svc) in enumerate(
        sorted(catalog_services_hr.items(), key=lambda kv: kv[1]["name_hr"].lower()), 1
    ):
        en = catalog_services_en.get(su, {})
        landing = page_by_url.get(su)
        gate = auth_gates_seen.get(su)
        if landing:
            access_status = "public_landing"
            landing_title = landing["page_title"]
            landing_text = landing["clean_text"][:12000]
            final_u = landing["final_url"]
        elif gate:
            access_status = "auth_gate"
            landing_title = ""
            landing_text = ""
            final_u = gate["final_url"]
        else:
            access_status = "unreachable_or_error"
            landing_title = ""
            landing_text = ""
            final_u = su

        services_out.append(
            {
                "service_id": f"eg_svc_{idx:04d}",
                "name_hr": svc["name_hr"],
                "name_en": en.get("name_en", ""),
                "url": su,
                "final_url": final_u,
                "description_hr": svc["description_hr"],
                "description_en": en.get("description_en", ""),
                "areas_hr": sorted(service_areas.get(su, set())),
                "target_groups_hr": svc["target_groups_hr"],
                "security_level_code": svc["security_level_code"],
                "security_level_label": svc["security_level_label"],
                "access_status": access_status,
                "auth_gate_reason": gate["reason"] if gate else None,
                "landing_title": landing_title,
                "landing_text": landing_text,
                "referencing_govhr_articles": sorted(service_backlinks.get(su, set())),
            }
        )

    _write_jsonl(out_dir / "pages.jsonl", pages_records)
    _write_jsonl(out_dir / "services_catalog.jsonl", services_out)
    _write_jsonl(out_dir / "attachments_inventory.jsonl", list(attachments_seen.values()))
    _write_jsonl(out_dir / "auth_gates.jsonl", list(auth_gates_seen.values()))
    _write_jsonl(out_dir / "crawl_errors.jsonl", errors_seen)

    total_bytes = sum(f.stat().st_size for f in out_dir.rglob("*") if f.is_file())
    scrape_map = {
        "schema_version": "1.0",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repository": "https://github.com/Shard-Labs/croatia-egradani-open-map",
        "privacy_boundary": (
            "100% public gov.hr / zivotne-situacije.gov.hr / public landing pages only; "
            "stateless public requests with zero authentication, zero NIAS login, and zero personal data."
        ),
        "counts": {
            "pages_crawled": len(pages_records),
            "catalog_services": len(services_out),
            "catalog_services_en_matched": sum(1 for s in services_out if s["name_en"]),
            "public_service_landings": sum(
                1 for s in services_out if s["access_status"] == "public_landing"
            ),
            "auth_gated_services": sum(
                1 for s in services_out if s["access_status"] == "auth_gate"
            ),
            "govhr_pages": sum(1 for p in pages_records if p["domain"] == "gov.hr"),
            "zivotne_pages": sum(
                1 for p in pages_records if p["domain"] == "zivotne-situacije.gov.hr"
            ),
            "external_public_pages": sum(
                1
                for p in pages_records
                if p["domain"] not in ("gov.hr", "zivotne-situacije.gov.hr")
            ),
            "attachments_discovered": len(attachments_seen),
            "auth_gates_skipped": len(auth_gates_seen),
            "errors": len(errors_seen),
            "total_snapshot_mb": round(total_bytes / (1024 * 1024), 2),
        },
        "archetype_counts": dict(archetype_counts),
        "domains_summary": {h: dict(c) for h, c in sorted(domain_stats.items())},
        "dom_inventory": {
            "gov_hr_top_ids": dict(govhr_ids.most_common(120)),
            "gov_hr_top_classes": dict(govhr_classes.most_common(150)),
            "zivotne_top_ids": dict(zivotne_ids.most_common(80)),
            "zivotne_top_classes": dict(zivotne_classes.most_common(120)),
            "forms_observed": list(form_signatures.values()),
        },
        "auth_gate_patterns": {
            "host_markers": list(AUTH_HOST_MARKERS),
            "path_markers": list(AUTH_PATH_MARKERS),
            "observed_auth_gates_sample": list(auth_gates_seen.values())[:40],
        },
        "attachments_by_ext": dict(Counter(a["ext"] for a in attachments_seen.values())),
    }
    (out_dir / "scrape_map.json").write_text(
        json.dumps(scrape_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return scrape_map


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Public crawler for gov.hr / e-Građani / zivotne-situacije.gov.hr"
    )
    ap.add_argument(
        "--out",
        "--out-dir",
        dest="out_dir",
        default="./output",
        help="Output snapshot directory (default: ./output)",
    )
    ap.add_argument("--delay", type=float, default=0.35, help="Minimum delay per host in seconds")
    ap.add_argument("--max-pages", type=int, default=3000)
    ap.add_argument("--skip-external", action="store_true")
    ap.add_argument(
        "--render-js",
        action="store_true",
        help="Optionally render JS-heavy public pages using headless Chrome/Playwright",
    )
    ap.add_argument(
        "--no-raw-html",
        action="store_true",
        help="Skip saving gzipped raw HTML files",
    )
    args = ap.parse_args()

    scrape_map = run_crawl(
        Path(args.out_dir),
        delay=args.delay,
        max_pages=args.max_pages,
        skip_external=args.skip_external,
        render_js=args.render_js,
        save_raw_html=not args.no_raw_html,
    )
    c = scrape_map["counts"]
    print(
        f"[DONE] pages={c['pages_crawled']} services={c['catalog_services']} "
        f"attachments={c['attachments_discovered']} auth_gates={c['auth_gates_skipped']} "
        f"errors={c['errors']} size={c['total_snapshot_mb']}MB",
        flush=True,
    )


if __name__ == "__main__":
    main()
