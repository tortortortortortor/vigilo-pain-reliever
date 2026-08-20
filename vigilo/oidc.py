"""Pure OIDC helpers. No I/O, no browser, no network -- all unit-testable.

The whole silent-auth mechanism lives here in about thirty lines, because the
web client uses implicit flow: the tokens come back in the URL *fragment* of a
302, so obtaining one is "build a URL, read a Location header, parse a fragment".
"""

from __future__ import annotations

import base64
import json
import secrets
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit

from .config import ClientConfig


@dataclass(frozen=True)
class AuthorizeRequest:
    url: str
    state: str
    nonce: str


def build_authorize_url(cfg: ClientConfig, *, prompt_none: bool) -> AuthorizeRequest:
    """Build a /connect/authorize URL matching the SPA's own parameters.

    `prompt_none=True` asks the IdP to answer from the existing SSO cookie
    without showing UI -- that is the silent-renew path. `False` is the
    interactive path that ends in BankID.
    """
    state = secrets.token_urlsafe(16)
    nonce = secrets.token_urlsafe(16)
    params = {
        "client_id": cfg.client_id,
        "redirect_uri": cfg.redirect_uri,
        "response_type": cfg.response_type,
        "scope": cfg.scope,
        "state": state,
        "nonce": nonce,
    }
    if prompt_none:
        params["prompt"] = "none"
    from .config import AUTHORIZE_ENDPOINT

    return AuthorizeRequest(f"{AUTHORIZE_ENDPOINT}?{urlencode(params)}", state, nonce)


@dataclass(frozen=True)
class ImplicitResponse:
    access_token: str | None = None
    id_token: str | None = None
    expires_in: int | None = None
    token_type: str | None = None
    scope: str | None = None
    session_state: str | None = None
    state: str | None = None
    error: str | None = None
    error_description: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.access_token)


def parse_implicit_fragment(location: str, *, expected_state: str) -> ImplicitResponse:
    """Parse the fragment of a redirect back from /connect/authorize.

    Raises ValueError on a state mismatch, and on a response that arrives as a
    query string instead of a fragment -- implicit responses are fragment-only,
    so a `?`-form answer means we are not talking to the endpoint we think.
    """
    split = urlsplit(location)
    if not split.fragment:
        if split.query and ("access_token" in split.query or "error" in split.query):
            raise ValueError(
                "authorize responded in the query string, not the fragment; "
                "this is not the implicit flow we configured"
            )
        raise ValueError(f"no fragment in redirect: {location!r}")

    q = parse_qs(split.fragment, keep_blank_values=True)

    def one(key: str) -> str | None:
        values = q.get(key)
        return values[0] if values else None

    returned_state = one("state")
    if returned_state != expected_state:
        raise ValueError(
            f"state mismatch: expected {expected_state!r}, got {returned_state!r}"
        )

    expires_raw = one("expires_in")
    return ImplicitResponse(
        access_token=one("access_token"),
        id_token=one("id_token"),
        expires_in=int(expires_raw) if expires_raw and expires_raw.isdigit() else None,
        token_type=one("token_type"),
        scope=one("scope"),
        session_state=one("session_state"),
        state=returned_state,
        error=one("error"),
        error_description=one("error_description"),
    )


def decode_jwt_unverified(token: str) -> dict:
    """Decode a JWT payload without verifying the signature.

    We are not making a trust decision here -- the token came to us over TLS
    from the IdP and is about to be handed straight back to that IdP's own API.
    We read it only to learn the expiry and the person/tenant ids the BFF keys on.
    """
    parts = token.split(".")
    if len(parts) < 2:
        raise ValueError("not a JWT")
    payload = parts[1]
    payload += "=" * (-len(payload) % 4)  # restore base64url padding
    return json.loads(base64.urlsafe_b64decode(payload))
