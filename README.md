# croatia-egradani-open-map

**Open-source map, DOM/URL blueprint, and modular public parsers for Croatia's e-Građani & `gov.hr` public service catalog**, maintained by [Shard Labs](https://shardlabs.io).

*Otvorena karta, DOM/URL nacrt i modularni parseri za javni katalog usluga sustava e-Građani i portala `gov.hr` (održava [Shard Labs](https://shardlabs.io)).*

---

## Overview / Pregled

**English:**  
This repository publishes a clean, machine-readable blueprint and open-source crawler/parser toolkit for navigating Croatia's public digital government portals (`gov.hr`, `zivotne-situacije.gov.hr`, and public linked official pages). It documents the public service catalog, page archetypes, CSS/DOM selectors, official attachment links, and NIAS authentication gates—using **100% unauthenticated public pages only**.

**Hrvatski:**  
Ovaj repozitorij donosi otvorenu, strojno čitljivu kartu i skup alata za parsiranje javnih stranica hrvatske digitalne uprave (`gov.hr`, `zivotne-situacije.gov.hr` i javnih službenih poveznica). Sadrži katalog e-usluga, arhetipove stranica, CSS/DOM selektore, popis službenih dokumenata i dokumentirane NIAS točke prijave—isključivo s **100% javnih stranica bez prijave**.

---

## Snapshot Counts (2026-12-10)

| Metric | Count | File / Source |
|---|---:|---|
| **e-Građani catalog services (`Katalog usluga`)** | **124** | [`data/services_catalog.jsonl`](data/services_catalog.jsonl) (124 matched in `/en/` mirror; 38 public landings, 83 NIAS/auth-gated, 3 unreachable/error) |
| **Public HTML pages crawled** | **2,188** | Summarized in [`data/scrape_map.json`](data/scrape_map.json) (971 `gov.hr`, 33 `zivotne-situacije.gov.hr`, 1,184 linked public `.gov.hr`/`.hr` pages) |
| **Inventoried official documents (PDF/DOCX/XLSX/etc.)** | **2,406** | [`data/attachments_inventory.jsonl`](data/attachments_inventory.jsonl) |
| **Documented NIAS / auth-gate catalog services** | **83** | Tracked in [`data/services_catalog.jsonl`](data/services_catalog.jsonl) (`150` total skipped auth/cert/login endpoints in [`data/auth_gates.jsonl`](data/auth_gates.jsonl)) |

---

## Architecture / Arhitektura

```text
croatia-egradani-open-map/
├── data/
│   ├── scrape_map.json              # URL patterns, page archetypes, DOM selectors, empirical #id/.class inventory
│   ├── services_catalog.jsonl       # 124 e-Građani services (HR/EN names, areas, NIAS level 1/2/3, backlinks)
│   ├── attachments_inventory.jsonl  # 2,407 public official document links (.pdf, .docx, .xlsx, etc.)
│   └── auth_gates.jsonl             # 140 NIAS / mTLS / login endpoints skipped cleanly without authentication
├── crawler/
│   ├── crawl_egradani.py            # Polite stateless recursive public crawler (--out, --delay, --max-pages)
│   ├── headless_chrome.py           # Optional headless Chrome / Playwright public renderer (strictly no auth/CAPTCHA bypass)
│   └── parsers/
│       ├── base.py                  # Shared PageParser ABC, URL normalizer, auth/CAPTCHA gate detector, DOM helpers
│       ├── govhr.py                 # GovHrParser for gov.hr catalog, themes, notices, and article guides
│       ├── zivotne_situacije.py     # ZivotneSituacijeParser for zivotne-situacije.gov.hr guides
│       ├── generic.py               # GenericPublicPageParser fallback for linked *.gov.hr / *.hr portals
│       └── __init__.py              # Parser registry (register_parser, get_parser, parse_public_page)
└── tests/                           # 100% offline unit tests using sanitized HTML fixtures
```

---

## Strict Public-Only & Polite Crawling Policy

1. **100% Public Data Only:** Only publicly accessible HTML pages and document URLs are indexed. Raw HTML snapshots (>37 MB) are **not** stored in Git.
2. **Zero Authentication / Zero Personal Data:** Requests are completely stateless. The crawler never uses NIAS credentials, client certificates, session state, or personal identifiers (OIB, case records, etc.).
3. **Explicit Refusal of Auth & CAPTCHA Gates:** Both `crawler/crawl_egradani.py` and `crawler/headless_chrome.py` pre-filter NIAS/SAML/OAuth/login URLs and immediately abort on password forms or visible CAPTCHA challenges. There is zero gate- or CAPTCHA-bypass code.
4. **Polite & Robots-Respectful Rates:** Per-host rate limiting defaults to `0.35s` in the crawler (`--delay`) and `0.5s` in `HostRateLimiter`. Always respect target portal terms and `robots.txt` when running live crawls.

---

## Quickstart

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run offline tests (zero network calls)
pytest -v

# Run a bounded polite crawl to a local directory
egradani-crawl --out ./output --max-pages 50 --delay 0.5
```

Optional headless rendering for JS-heavy public subportals (requires Playwright or local Chrome/Chromium):

```bash
pip install -e ".[headless]"
python -c 'from crawler.headless_chrome import render_public_page; print(render_public_page("https://gov.hr/").backend)'
```

---

## How to Contribute Parsers / Kako doprinijeti parserima

Contributors can add structured DOM parsers for any Croatian public portal (`*.gov.hr`, municipal portals, agencies) without modifying core crawler logic:

1. Create a module in `crawler/parsers/<portal_name>.py` subclassing `PageParser` from `crawler/parsers/base.py`.
2. Implement `can_parse(self, final_url: str) -> bool` and `parse(self, url: str, final_url: str, html: str, hint_type: str = "") -> Dict[str, Any]`.
3. Register it in `crawler/parsers/__init__.py` (or dynamically via `register_parser(...)`).
4. Add an offline sanitized HTML fixture in `tests/fixtures/` and unit tests in `tests/`.
5. Ensure zero auth bypass, zero personal data, and passing offline tests (`pytest -v`).

---

## License

MIT License — see [LICENSE](LICENSE). Built by [Shard Labs](https://shardlabs.io).
