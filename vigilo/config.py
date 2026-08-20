"""Verified constants, plus the machinery to notice when they stop being true.

Every value here was read live from the portal (see DESIGN.md). The client_id
and scope come from a content-hashed JS bundle, so they *will* drift eventually.
`derive_client_config` re-reads them from the live site; `check_config_drift`
reports the difference. Drift is detected on demand and automatically whenever
auth fails, so a portal change surfaces as "the portal changed" rather than as
a mysterious logged-out loop.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import httpx

AUTHORITY = "https://auth.prod.vigilo-oas.no"
AUTHORIZE_ENDPOINT = f"{AUTHORITY}/connect/authorize"
TOKEN_ENDPOINT = f"{AUTHORITY}/connect/token"
END_SESSION_ENDPOINT = f"{AUTHORITY}/connect/endsession"

WEB_ORIGIN = "https://web-parent.prod.vigilo-oas.no"
API_ROOT = f"{WEB_ORIGIN}/api"

CLIENT_ID = "fc442667-55b1-4072-ad4d-937133874514.WEB"
REDIRECT_URI = f"{WEB_ORIGIN}/login/sso-token/"
SCOPE = "openid vigiloprofile"
RESPONSE_TYPE = "id_token token"

# Presented to both the portal and the IdP. A plausible desktop Chrome on macOS;
# we are a browser client using the site's own web client, so we should look like one.
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36"
)
LOCALE = "nb-NO"
TIMEZONE = "Europe/Oslo"

# Treat a token as spent this many seconds before its real expiry.
TOKEN_SKEW_SECONDS = 120.0

# If no run has succeeded in this long, say so loudly regardless of what the
# current run believes. Catches "everything returns 200 but nothing is right".
MAX_QUIET_HOURS = 18.0

STATE_DIR = Path(
    os.environ.get("VIGILO_STATE_DIR", Path.home() / ".vigilo-pain-reliever")
).expanduser()


@dataclass(frozen=True)
class ClientConfig:
    """The OIDC client parameters the SPA uses. Ours must match its, exactly."""

    client_id: str = CLIENT_ID
    redirect_uri: str = REDIRECT_URI
    scope: str = SCOPE
    response_type: str = RESPONSE_TYPE
    api_root: str = API_ROOT
    source: str = "hardcoded"


DEFAULT_CLIENT_CONFIG = ClientConfig()

_BUNDLE_RE = re.compile(r'src="(/static/js/main\.[0-9a-f]+\.js)"')
_API_ROOT_RE = re.compile(r'apiRoot:\s*"([^"]+)"')
_CLIENT_ID_RE = re.compile(r'client_id:"([^"]+)"')
_RESPONSE_TYPE_RE = re.compile(r'response_type:"([^"]+)"')
# The bundle contains several `scope:"..."` literals (e.g. a stray `scope:"col"`
# from an unrelated table component), so match only the one that looks like ours.
_SCOPE_RE = re.compile(r'scope:"(openid[^"]*)"')


def derive_client_config(http: httpx.Client) -> ClientConfig:
    """Re-read the client config from the live portal.

    Fetches index.html to find the current hashed bundle, then greps the bundle
    and settings.js. Used by `doctor` and on any auth failure.
    """
    index = http.get(f"{WEB_ORIGIN}/", timeout=30).text
    bundle_match = _BUNDLE_RE.search(index)
    if not bundle_match:
        raise ValueError("could not find the main JS bundle in index.html")
    bundle = http.get(f"{WEB_ORIGIN}{bundle_match.group(1)}", timeout=120).text
    settings = http.get(f"{WEB_ORIGIN}/settings.js", timeout=30).text

    def need(pattern: re.Pattern[str], haystack: str, what: str) -> str:
        m = pattern.search(haystack)
        if not m:
            raise ValueError(f"could not find {what} in the live portal")
        return m.group(1)

    return ClientConfig(
        client_id=need(_CLIENT_ID_RE, bundle, "client_id"),
        redirect_uri=REDIRECT_URI,  # built from window.location at runtime; not literal in the bundle
        scope=need(_SCOPE_RE, bundle, "scope"),
        response_type=need(_RESPONSE_TYPE_RE, bundle, "response_type"),
        api_root=need(_API_ROOT_RE, settings, "apiRoot"),
        source=bundle_match.group(1),
    )


def check_config_drift(http: httpx.Client) -> list[str]:
    """Return human-readable differences between our constants and the live site."""
    live = derive_client_config(http)
    drifts: list[str] = []
    for field in ("client_id", "scope", "response_type", "api_root"):
        ours = getattr(DEFAULT_CLIENT_CONFIG, field)
        theirs = getattr(live, field)
        if ours != theirs:
            drifts.append(f"{field}: we have {ours!r}, the portal now uses {theirs!r}")
    return drifts
