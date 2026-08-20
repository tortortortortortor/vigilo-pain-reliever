"""The only Playwright code in the project.

Used for exactly one thing: the interactive BankID ceremony, where a human is
present. Everything after that runs on plain httpx with the exported cookies,
which keeps the scheduled path free of browser fragility.

Two implementation details are load-bearing:

1. We use a normal (non-persistent) context plus an exported cookie jar, not
   `launch_persistent_context`. Chromium does not reliably persist session
   cookies across persistent-context launches, and there are macOS reports of a
   headless launch failing to read cookies a headed session wrote to the same
   profile dir. See DESIGN.md.

2. We intercept the redirect back to /login/sso-token/ and serve our own page.
   Otherwise the real SPA boots, calls signinRedirectCallback(), consumes the
   fragment and rewrites the URL -- racing us for the tokens we came for.
"""

from __future__ import annotations

import re
from typing import Any

from .config import LOCALE, TIMEZONE, USER_AGENT, ClientConfig
from .oidc import ImplicitResponse, build_authorize_url, parse_implicit_fragment

_DONE_PAGE = """<!doctype html><html lang="nb"><head><meta charset="utf-8">
<title>Ferdig</title><style>
body{font-family:-apple-system,BlinkMacSystemFont,sans-serif;display:flex;
align-items:center;justify-content:center;height:100vh;margin:0;background:#0f172a;color:#e2e8f0}
div{text-align:center}h1{font-weight:600;font-size:1.4rem;margin:0 0 .5rem}
p{color:#94a3b8;margin:0}</style></head><body><div>
<h1>Innlogging fullf&oslash;rt</h1><p>Du kan lukke dette vinduet.</p>
</div></body></html>"""


class BrowserSession:
    """Context manager around a Playwright browser + context."""

    def __init__(self, *, headless: bool = False, cookie_state: dict | None = None) -> None:
        self._headless = headless
        self._cookie_state = cookie_state
        self._pw: Any = None
        self._browser: Any = None
        self.context: Any = None

    def __enter__(self) -> "BrowserSession":
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        launch_kwargs: dict[str, Any] = {
            "headless": self._headless,
            "args": ["--disable-blink-features=AutomationControlled"],
        }
        # Prefer the human's real Chrome for the login: ID-porten/BankID is the
        # one place bot-detection could plausibly bite, and it is also the one
        # place a human is watching. Fall back to bundled Chromium.
        try:
            self._browser = self._pw.chromium.launch(channel="chrome", **launch_kwargs)
        except Exception:
            self._browser = self._pw.chromium.launch(**launch_kwargs)

        self.context = self._browser.new_context(
            user_agent=USER_AGENT,
            locale=LOCALE,
            timezone_id=TIMEZONE,
            storage_state={"cookies": (self._cookie_state or {}).get("cookies", []), "origins": []}
            if self._cookie_state
            else None,
        )
        return self

    def __exit__(self, *exc: object) -> None:
        for closer in (self.context, self._browser):
            try:
                if closer:
                    closer.close()
            except Exception:
                pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass

    def interactive_login(self, cfg: ClientConfig, *, timeout_s: int = 600) -> ImplicitResponse:
        """Open the portal, let the human do BankID, and capture the tokens."""
        req = build_authorize_url(cfg, prompt_none=False)
        page = self.context.new_page()

        # Serve our own page at the callback so the SPA never consumes the fragment.
        page.route(
            re.compile(r"^https://web-parent\.prod\.vigilo-oas\.no/login/sso-token/"),
            lambda route: route.fulfill(status=200, content_type="text/html; charset=utf-8", body=_DONE_PAGE),
        )

        page.goto(req.url, wait_until="domcontentloaded")
        page.wait_for_url(
            lambda url: "/login/sso-token/" in url,
            timeout=timeout_s * 1000,
        )
        location = page.url
        page.close()
        return parse_implicit_fragment(location, expected_state=req.state)

    def export_cookies(self) -> dict:
        state = self.context.storage_state()
        return {"cookies": state.get("cookies", []), "origins": []}
