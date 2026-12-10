"""Shared URL normalization, auth-gate detection, and DOM extraction primitives."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter
import hashlib
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Set, Tuple

from bs4 import BeautifulSoup, Tag

AUTH_HOST_MARKERS = (
    "nias.gov.hr",
    "eusluge-nav.gov.hr",
    "mojprofil.gov.hr",
    "epass.gov.hr",
    "mtoken.gov.hr",
    "login.",
    "sso.",
    "auth.",
)

AUTH_PATH_MARKERS = (
    "sendauthnrequest",
    "send-authentication-request",
    "/saml",
    "/oauth",
    "/openid",
    "/login",
    "/sso",
    "nias_sso",
    "niassignonrequest",
    "nias.aspx",
    "servisinias",
    "loginnias",
    "/fincollect/auth",
    "e_gradani.aspx",
    "promjenasubjekta",
)

_NIAS_SEGMENT_RE = re.compile(r"(?:^|/)nias(?:/|$)", re.IGNORECASE)

AUTH_TITLE_MARKERS = (
    "nias",
    "prijava u sustav",
    "prijava korisnika",
    "autentikacija",
    "single sign-on",
)

SKIP_EXTERNAL_HOSTS = {
    "facebook.com",
    "www.facebook.com",
    "m.facebook.com",
    "twitter.com",
    "www.twitter.com",
    "x.com",
    "www.x.com",
    "youtube.com",
    "www.youtube.com",
    "youtu.be",
    "instagram.com",
    "www.instagram.com",
    "linkedin.com",
    "www.linkedin.com",
    "narodne-novine.nn.hr",
    "zakon.hr",
    "www.zakon.hr",
    "eur-lex.europa.eu",
    "fonts.googleapis.com",
    "www.googletagmanager.com",
    "cse.google.com",
}

BINARY_EXTS = (
    ".pdf",
    ".docx",
    ".doc",
    ".xlsx",
    ".xls",
    ".pptx",
    ".ppt",
    ".odt",
    ".ods",
    ".rtf",
    ".zip",
    ".rar",
    ".7z",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".mp3",
    ".mp4",
    ".avi",
    ".ics",
)

DOC_EXTS = {
    ".pdf",
    ".docx",
    ".doc",
    ".xlsx",
    ".xls",
    ".pptx",
    ".ppt",
    ".odt",
    ".ods",
    ".rtf",
    ".zip",
}

CAPTCHA_TEXT_MARKERS = (
    "verify you are human",
    "cf-turnstile",
    "g-recaptcha-response",
    "hcaptcha",
)


def normalize_url(raw_url: str, base_url: str = "https://gov.hr/") -> Optional[str]:
    """Canonicalize a public HTTP/HTTPS URL and strip tracking parameters."""
    if not raw_url:
        return None
    u = raw_url.strip()
    if not u or u.startswith("#"):
        return None
    low = u.lower()
    if low.startswith(("mailto:", "tel:", "javascript:", "data:")):
        return None
    if u.startswith("//"):
        u = "https:" + u
    joined = urllib.parse.urljoin(base_url, u)
    p = urllib.parse.urlparse(joined)
    if p.scheme not in ("http", "https") or not p.netloc:
        return None
    host = p.netloc.lower()
    if ":" in host:
        hostname, _, port = host.rpartition(":")
        if not hostname or not port.isdigit():
            return None
    if host in ("gov.hr", "www.gov.hr", "zivotne-situacije.gov.hr"):
        scheme = "https"
        if host == "www.gov.hr":
            host = "gov.hr"
    else:
        scheme = p.scheme

    path = p.path or "/"
    path = re.sub(r"/{2,}", "/", path)
    path = urllib.parse.quote(urllib.parse.unquote(path), safe="/:@-._~!$&'()*+,;=")

    q_pairs = urllib.parse.parse_qsl(p.query, keep_blank_values=False)
    if host == "gov.hr":
        allowed_q = {"katalog", "podrucje", "korisnici", "sigurnost", "page"}
        q_pairs = [(k, v) for k, v in q_pairs if k in allowed_q]
        if "/rezultati-pretrazivanja/" in path:
            return None
        if path.startswith("/en/") and "/catalogue-of-services/" not in path:
            return None
    else:
        q_pairs = [
            (k, v)
            for k, v in q_pairs
            if not k.lower().startswith(("utm_", "fbclid", "gclid"))
        ]

    query = urllib.parse.urlencode(q_pairs, doseq=True)
    return urllib.parse.urlunparse((scheme, host, path, "", query, ""))


def is_auth_url(url: str) -> bool:
    """Return True if the URL targets NIAS, SAML/OAuth, or a known login endpoint."""
    p = urllib.parse.urlparse(url)
    host = p.netloc.lower()
    path_q = (p.path + "?" + p.query).lower()
    if any(m in host for m in AUTH_HOST_MARKERS):
        return True
    if any(m in path_q for m in AUTH_PATH_MARKERS):
        return True
    if _NIAS_SEGMENT_RE.search(p.path):
        return True
    return False


def url_ext(url: str) -> str:
    """Return lowercase binary/document extension if the URL path ends with one."""
    path = urllib.parse.urlparse(url).path.lower()
    for ext in BINARY_EXTS:
        if path.endswith(ext):
            return ext
    return ""


def sha256_text(text: str) -> str:
    """Return hex SHA-256 digest of a UTF-8 string."""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def clean_ws(text: str) -> str:
    """Collapse whitespace per line and drop empty lines."""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def detect_auth_or_captcha_html(soup: BeautifulSoup, final_url: str = "") -> Optional[str]:
    """Detect login forms, NIAS SAML gates, or visible CAPTCHA challenges in HTML.

    Note: gov.hr embeds an invisible reCAPTCHA v3 enterprise script on its feedback
    form; only treat explicit challenge widgets or non-article reCAPTCHA gates as
    CAPTCHA challenges. Public gov.hr <article> pages mentioning NIAS in the title
    are also exempt from title-based auth classification.
    """
    if final_url and is_auth_url(final_url):
        return f"redirected_to_auth:{final_url}"

    has_article = soup.find("article") is not None
    title = soup.title.get_text(" ", strip=True).lower() if soup.title else ""
    if any(m in title for m in AUTH_TITLE_MARKERS) and not has_article:
        return f"auth_title:{title[:80]}"

    if soup.find("input", {"type": "password"}):
        return "password_form_present"

    for fm in soup.find_all("form"):
        action = (fm.get("action") or "").strip()
        if action and is_auth_url(urllib.parse.urljoin(final_url or "https://gov.hr/", action)):
            return "saml_autosubmit_gate"
        if fm.find("input", {"name": re.compile(r"^SAMLRequest$", re.IGNORECASE)}):
            return "saml_autosubmit_gate"

    if soup.select_one(
        ".cf-turnstile, .h-captcha, iframe[src*='turnstile'], iframe[src*='hcaptcha']"
    ):
        return "captcha_challenge"

    txt_low = (soup.get_text(" ", strip=True)[:2000]).lower()
    if "prijava putem nias" in txt_low and len(txt_low) < 1200:
        return "nias_login_gate"

    has_recaptcha_or_marker = bool(
        soup.select_one(".g-recaptcha, iframe[src*='recaptcha']")
        or any(m in txt_low for m in CAPTCHA_TEXT_MARKERS)
    )
    if has_recaptcha_or_marker and not has_article:
        return "captcha_challenge"

    return None


def extract_dom_signature(root: Optional[Tag]) -> Dict[str, Any]:
    """Collect unique element#id, element.class, and top tag frequencies under root."""
    if root is None:
        return {"ids": [], "classes": [], "tag_counts": {}}
    ids: Set[str] = set()
    classes: Set[str] = set()
    tags: Counter[str] = Counter()
    for el in root.find_all(True):
        tags[el.name] += 1
        if el.get("id"):
            ids.add(f"{el.name}#{el.get('id')}")
        for c in el.get("class") or []:
            classes.add(f"{el.name}.{c}")
    return {
        "ids": sorted(ids),
        "classes": sorted(classes),
        "tag_counts": dict(tags.most_common(40)),
    }


def extract_tables(root: Optional[Tag]) -> List[Dict[str, Any]]:
    """Extract HTML tables under root (headers and up to 250 rows each)."""
    if root is None:
        return []
    out: List[Dict[str, Any]] = []
    for tbl in root.find_all("table"):
        headers = [th.get_text(" ", strip=True) for th in tbl.select("thead th")]
        rows = []
        for tr in tbl.find_all("tr"):
            cells = [td.get_text(" ", strip=True) for td in tr.find_all(["th", "td"])]
            if any(cells):
                rows.append(cells)
        if rows:
            out.append({"headers": headers, "row_count": len(rows), "rows": rows[:250]})
    return out


def extract_forms(root: Optional[Tag]) -> List[Dict[str, Any]]:
    """Extract public HTML form schemas (never fills or submits forms)."""
    if root is None:
        return []
    out: List[Dict[str, Any]] = []
    for f in root.find_all("form"):
        fields = [
            {
                "tag": inp.name,
                "type": inp.get("type"),
                "name": inp.get("name"),
                "id": inp.get("id"),
            }
            for inp in f.find_all(["input", "select", "textarea", "button"])
        ]
        out.append(
            {
                "id": f.get("id"),
                "name": f.get("name"),
                "action": f.get("action"),
                "method": (f.get("method") or "get").lower(),
                "fields": fields[:30],
            }
        )
    return out


def extract_links_and_attachments(
    root: Tag,
    final_url: str,
    exclude_share: bool = False,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Partition normalized <a href> links under root into outgoing HTML links and doc attachments."""
    outgoing_links: List[Dict[str, Any]] = []
    attachments: List[Dict[str, Any]] = []
    for a in root.find_all("a", href=True):
        href = a["href"]
        if exclude_share and any(s in href for s in ("facebook.com/sharer", "twitter.com/share")):
            continue
        nu = normalize_url(href, final_url)
        if not nu:
            continue
        ext = url_ext(nu)
        rec = {"url": nu, "text": a.get_text(" ", strip=True)[:200], "ext": ext}
        if ext in DOC_EXTS:
            attachments.append(rec)
        elif not ext:
            outgoing_links.append(rec)
    return outgoing_links, attachments


def parse_security_code(sec_text: Optional[str], sec_classes: List[str]) -> Optional[int]:
    """Parse NIAS security level (1=low, 2=significant, 3=high) from label or CSS class."""
    if sec_text:
        m = re.search(r"\((\d)\)", sec_text)
        if m:
            return int(m.group(1))
    if "high" in sec_classes:
        return 3
    if "medium" in sec_classes or "significant" in sec_classes:
        return 2
    if "low" in sec_classes:
        return 1
    return None


class PageParser(ABC):
    """Base interface for modular Croatian public portal HTML parsers."""

    name: str = "base"

    @abstractmethod
    def can_parse(self, final_url: str) -> bool:
        """Return True if this parser handles the given canonical URL."""

    @abstractmethod
    def parse(
        self,
        url: str,
        final_url: str,
        html: str,
        hint_type: str = "",
    ) -> Dict[str, Any]:
        """Parse public HTML into a structured dictionary."""
