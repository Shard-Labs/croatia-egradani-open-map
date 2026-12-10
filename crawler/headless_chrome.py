"""Optional polite headless Chrome / Playwright renderer for JS-heavy public pages.

Strictly scoped to unauthenticated public Croatian government portals:
  - Refuses NIAS, SAML, OAuth, and login URLs prior to navigation.
  - Refuses password forms and CAPTCHA challenges after rendering (never solves or bypasses).
  - Enforces per-host rate limiting and ephemeral incognito browser contexts.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Callable, Dict, Optional
import urllib.parse

from bs4 import BeautifulSoup

from crawler.parsers.base import (
    detect_auth_or_captcha_html,
    is_auth_url,
    normalize_url,
)

DEFAULT_CHROME_CANDIDATES = (
    "google-chrome",
    "chromium",
    "chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)


class GateRefusalError(RuntimeError):
    """Base error raised when a URL or rendered page hits an auth or anti-bot gate."""


class AuthGateError(GateRefusalError):
    """Raised when a target URL or rendered page requires authentication/NIAS."""


class CaptchaGateError(GateRefusalError):
    """Raised when a rendered page presents a CAPTCHA challenge (never bypassed)."""


@dataclass(frozen=True)
class RenderedPage:
    """Result of rendering a public HTML page."""

    url: str
    final_url: str
    html: str
    backend: str


class HostRateLimiter:
    """Simple monotonic per-host rate limiter."""

    def __init__(
        self,
        min_delay_seconds: float = 0.5,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if min_delay_seconds < 0:
            raise ValueError("min_delay_seconds must be non-negative")
        self.min_delay_seconds = min_delay_seconds
        self.sleep_fn = sleep_fn
        self._last_seen: Dict[str, float] = defaultdict(float)

    def wait(self, url: str, sleep_fn: Optional[Callable[[float], None]] = None) -> float:
        """Sleep if needed to respect min_delay_seconds for url's host; returns wait seconds."""
        host = urllib.parse.urlparse(url).netloc.lower()
        now = time.monotonic()
        last = self._last_seen.get(host, 0.0)
        elapsed = now - last if last else self.min_delay_seconds
        remaining = max(0.0, self.min_delay_seconds - elapsed)
        if remaining > 0:
            (sleep_fn or self.sleep_fn)(remaining)
        self._last_seen[host] = time.monotonic()
        return remaining


def find_chrome_binary(explicit_path: Optional[str] = None) -> Optional[str]:
    """Locate a local Chrome/Chromium executable without hardcoding user-home paths."""
    candidates = []
    if explicit_path:
        candidates.append(explicit_path)
    env_bin = os.environ.get("CHROME_BIN")
    if env_bin:
        candidates.append(env_bin)
    candidates.extend(DEFAULT_CHROME_CANDIDATES)

    for cand in candidates:
        if os.path.isabs(cand):
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
        else:
            found = shutil.which(cand)
            if found:
                return found
    return None


def _validate_public_target(raw_url: str) -> str:
    norm = normalize_url(raw_url)
    if not norm:
        raise ValueError(f"Invalid or unsupported URL: {raw_url!r}")
    if is_auth_url(norm):
        raise AuthGateError(f"Refusing auth/NIAS URL: {norm}")
    return norm


def _validate_rendered_dom(html: str, final_url: str) -> None:
    soup = BeautifulSoup(html, "html.parser")
    gate = detect_auth_or_captcha_html(soup, final_url)
    if gate == "captcha_challenge":
        raise CaptchaGateError(f"CAPTCHA challenge detected at {final_url}; refusing bypass")
    if gate:
        raise AuthGateError(f"Authentication gate ({gate}) detected at {final_url}")


def render_with_chrome_cli(
    url: str,
    *,
    chrome_bin: Optional[str] = None,
    timeout_seconds: int = 25,
    virtual_time_budget_ms: int = 6000,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> RenderedPage:
    """Render a public page via headless Chromium `--dump-dom` in an ephemeral profile."""
    target = _validate_public_target(url)
    binary = find_chrome_binary(chrome_bin)
    if not binary:
        raise FileNotFoundError(
            "No Chrome/Chromium binary found; install Chrome or set CHROME_BIN"
        )

    with tempfile.TemporaryDirectory(prefix="egradani_chrome_") as profile_dir:
        cmd = [
            binary,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--incognito",
            f"--user-data-dir={profile_dir}",
            f"--virtual-time-budget={virtual_time_budget_ms}",
            "--dump-dom",
            target,
        ]
        proc = runner(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=True,
        )
    html = proc.stdout or ""
    _validate_rendered_dom(html, target)
    return RenderedPage(url=url, final_url=target, html=html, backend="chrome_cli")


def render_with_playwright(
    url: str,
    *,
    timeout_seconds: int = 25,
    wait_until: str = "networkidle",
) -> RenderedPage:
    """Render a public page via optional Playwright in an incognito context."""
    target = _validate_public_target(url)
    try:
        from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ImportError(
            "Playwright is not installed; install with `pip install .[headless]`"
        ) from exc

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            context = browser.new_context(locale="hr-HR")
            page = context.new_page()
            page.goto(target, wait_until=wait_until, timeout=timeout_seconds * 1000)
            final_url = normalize_url(page.url) or page.url
            if is_auth_url(final_url):
                raise AuthGateError(f"Redirected to auth gate: {final_url}")
            html = page.content()
        finally:
            browser.close()

    _validate_rendered_dom(html, final_url)
    return RenderedPage(url=url, final_url=final_url, html=html, backend="playwright")


def render_public_page(
    url: str,
    *,
    backend: str = "auto",
    chrome_bin: Optional[str] = None,
    timeout_seconds: int = 25,
    rate_limiter: Optional[HostRateLimiter] = None,
) -> RenderedPage:
    """Render a strictly public page using Playwright or local headless Chrome.

    Raises AuthGateError or CaptchaGateError if an authentication or CAPTCHA gate
    is encountered; never persists session state or bypasses gates.
    """
    target = _validate_public_target(url)
    if rate_limiter is not None:
        rate_limiter.wait(target)

    if backend == "playwright":
        return render_with_playwright(target, timeout_seconds=timeout_seconds)
    if backend == "chrome_cli":
        return render_with_chrome_cli(
            target, chrome_bin=chrome_bin, timeout_seconds=timeout_seconds
        )
    if backend != "auto":
        raise ValueError(f"Unsupported backend: {backend!r}")

    try:
        return render_with_playwright(target, timeout_seconds=timeout_seconds)
    except ImportError:
        return render_with_chrome_cli(
            target, chrome_bin=chrome_bin, timeout_seconds=timeout_seconds
        )
