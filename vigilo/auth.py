"""The auth ladder: cheapest rung first, human last.

  1. cached access token with time left        -> no network at all
  2. silent renew (prompt=none over httpx)     -> ~200ms, no browser
  3. interactive BankID                        -> only when a human asked for it
  4. otherwise: say so loudly and give up      -> never a quiet "nothing new"

Rung 2 is the whole trick. Because the web client uses implicit flow, renewing
is a single GET whose answer is in the Location header -- no browser, no page
render, no SPA. Playwright is needed only for rung 3.

Note there is deliberately no refresh_token rung: the web client requests
`openid vigiloprofile` with no `offline_access`, and implicit flow does not
issue refresh tokens. The SSO cookie is the only durable artifact.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from . import storage
from .config import USER_AGENT, ClientConfig, DEFAULT_CLIENT_CONFIG
from .errors import (
    ConfigDriftError,
    HumanInterventionRequired,
    SilentAuthFailed,
    TransientNetworkError,
)
from .oidc import build_authorize_url, parse_implicit_fragment
from .storage import TokenBundle


def _merge_cookies_back(state: dict | None, client: httpx.Client) -> dict:
    """Fold any Set-Cookie updates back into the stored jar.

    IdentityServer may slide the session cookie on each use; dropping that would
    silently shorten our unattended window.
    """
    state = state or {"cookies": [], "origins": []}
    by_name = {c["name"]: c for c in state.get("cookies", [])}
    for cookie in client.cookies.jar:
        if not (cookie.domain or "").lstrip(".").endswith("vigilo-oas.no"):
            continue
        existing = by_name.get(cookie.name)
        if existing:
            existing["value"] = cookie.value
            if cookie.expires:
                existing["expires"] = float(cookie.expires)
        else:
            by_name[cookie.name] = {
                "name": cookie.name,
                "value": cookie.value,
                "domain": cookie.domain,
                "path": cookie.path or "/",
                "expires": float(cookie.expires) if cookie.expires else -1,
                "httpOnly": False,
                "secure": bool(cookie.secure),
                "sameSite": "Lax",
            }
    return {"cookies": list(by_name.values()), "origins": []}


def silent_renew(cfg: ClientConfig = DEFAULT_CLIENT_CONFIG) -> TokenBundle:
    """Rung 2. Ask the IdP to answer from the SSO cookie, without any UI.

    Raises SilentAuthFailed if the session is gone (routine -- it just means the
    cookie expired), and ConfigDriftError if the endpoint answers with an HTML
    error page instead of a redirect (which means our client parameters are
    stale, not that we are logged out -- a distinction that matters a lot).
    """
    state = storage.load_cookie_state()
    cookies = storage.cookies_for_httpx(state)
    if not cookies:
        raise SilentAuthFailed("no_session", "no stored cookies; log in first")

    req = build_authorize_url(cfg, prompt_none=True)
    try:
        with httpx.Client(
            headers={"user-agent": USER_AGENT, "accept-language": "nb-NO,nb;q=0.9"},
            cookies=cookies,
            follow_redirects=False,
            timeout=30,
        ) as client:
            resp = client.get(req.url)
            new_state = _merge_cookies_back(state, client)
    except httpx.HTTPError as exc:
        raise TransientNetworkError(f"silent renew request failed: {exc}") from exc

    if resp.status_code == 200:
        raise ConfigDriftError(
            "/connect/authorize returned an HTML error page instead of a redirect. "
            "Our client_id/redirect_uri/scope are probably stale -- run `vigilo doctor`."
        )
    if resp.status_code not in (301, 302, 303, 307, 308):
        raise TransientNetworkError(f"unexpected status from authorize: {resp.status_code}")

    location = resp.headers.get("location", "")
    result = parse_implicit_fragment(location, expected_state=req.state)

    if not result.ok:
        raise SilentAuthFailed(result.error or "unknown", result.error_description)

    storage.save_cookie_state(new_state)
    bundle = TokenBundle.from_implicit(result.access_token, result.expires_in, result.id_token)
    storage.save_token(bundle)
    return bundle


def interactive_login(cfg: ClientConfig = DEFAULT_CLIENT_CONFIG, *, timeout_s: int = 600) -> TokenBundle:
    """Rung 3. Open a real browser and let the human do BankID."""
    from .session import BrowserSession

    with BrowserSession(headless=False, cookie_state=storage.load_cookie_state()) as sess:
        result = sess.interactive_login(cfg, timeout_s=timeout_s)
        cookies = sess.export_cookies()

    if not result.ok:
        raise HumanInterventionRequired(
            f"login did not complete: {result.error or 'no access token returned'}"
        )

    storage.save_cookie_state(cookies)
    bundle = TokenBundle.from_implicit(result.access_token, result.expires_in, result.id_token)
    storage.save_token(bundle)
    return bundle


def get_access_token(
    *,
    allow_interactive: bool = False,
    notify: Callable[[str], None] | None = None,
    cfg: ClientConfig = DEFAULT_CLIENT_CONFIG,
) -> TokenBundle:
    """Walk the ladder.

    `allow_interactive` is False for scheduled runs -- a launchd job must never
    pop a browser window at someone. It is True only when a human typed
    `vigilo login` into a terminal.
    """
    cached = storage.load_token()
    if cached and cached.is_usable():
        return cached

    try:
        return silent_renew(cfg)
    except SilentAuthFailed:
        if not allow_interactive:
            if notify:
                notify("Vigilo trenger ny innlogging - kjør `vigilo login`")
            raise HumanInterventionRequired(
                "the Vigilo session has expired; run `vigilo login` to sign in with BankID"
            ) from None

    return interactive_login(cfg)
