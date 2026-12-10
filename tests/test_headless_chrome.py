"""Offline unit tests for crawler.headless_chrome safety gates and rate limiting."""

from __future__ import annotations

import subprocess
from pathlib import Path
import unittest
from unittest.mock import patch

from crawler.headless_chrome import (
    AuthGateError,
    CaptchaGateError,
    HostRateLimiter,
    find_chrome_binary,
    render_public_page,
    render_with_chrome_cli,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class HeadlessChromeSafetyTests(unittest.TestCase):
    def test_refuses_nias_and_login_urls_before_launching_browser(self) -> None:
        for auth_url in (
            "https://nias.gov.hr/Authentication/Step2",
            "https://visokoobrazovanje.hr/saml2/authenticate/NIAS",
            "https://mojprofil.gov.hr/",
        ):
            with self.assertRaises(AuthGateError):
                render_public_page(auth_url, backend="chrome_cli")

    def test_chrome_cli_renders_public_dom_with_incognito_ephemeral_profile(self) -> None:
        public_html = (FIXTURES / "govhr_article.html").read_text(encoding="utf-8")
        seen_cmds = []

        def fake_runner(cmd, **kwargs):
            seen_cmds.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=public_html, stderr="")

        with patch("crawler.headless_chrome.find_chrome_binary", return_value="/usr/bin/chromium"):
            res = render_with_chrome_cli(
                "https://gov.hr/hr/e-putovnica/100",
                runner=fake_runner,
            )

        self.assertEqual(res.backend, "chrome_cli")
        self.assertIn("e-Putovnica", res.html)
        self.assertEqual(len(seen_cmds), 1)
        self.assertIn("--incognito", seen_cmds[0])
        self.assertIn("--dump-dom", seen_cmds[0])

    def test_chrome_cli_refuses_password_and_captcha_gates(self) -> None:
        nias_html = (FIXTURES / "nias_gate.html").read_text(encoding="utf-8")
        captcha_html = (
            "<html><head><title>Gate</title></head>"
            "<body><div class='cf-turnstile' data-sitekey='1x000'></div></body></html>"
        )

        with patch("crawler.headless_chrome.find_chrome_binary", return_value="/usr/bin/chromium"):
            with self.assertRaises(AuthGateError):
                render_with_chrome_cli(
                    "https://example.hr/public",
                    runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=nias_html, stderr=""),
                )

            with self.assertRaises(CaptchaGateError):
                render_with_chrome_cli(
                    "https://example.hr/public",
                    runner=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=captcha_html, stderr=""),
                )

    def test_host_rate_limiter_enforces_delay_per_host(self) -> None:
        limiter = HostRateLimiter(min_delay_seconds=0.5)
        sleeps = []
        first = limiter.wait("https://gov.hr/a", sleep_fn=sleeps.append)
        second = limiter.wait("https://gov.hr/b", sleep_fn=sleeps.append)
        other_host = limiter.wait("https://zivotne-situacije.gov.hr/", sleep_fn=sleeps.append)

        self.assertEqual(first, 0.0)
        self.assertGreater(second, 0.0)
        self.assertEqual(other_host, 0.0)
        self.assertEqual(len(sleeps), 1)

    def test_find_chrome_binary_returns_none_when_missing(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with patch("shutil.which", return_value=None):
                with patch("os.path.isfile", return_value=False):
                    self.assertIsNone(find_chrome_binary())


if __name__ == "__main__":
    unittest.main()
