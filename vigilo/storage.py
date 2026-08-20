"""Persistence of the two things that matter: the SSO cookies and the token.

Secrets live as 0600 files inside a 0700 directory rather than in the macOS
Keychain. That is a deliberate choice, not laziness:

  * Keychain ACLs are granted per-binary. The moment the venv is rebuilt or
    Python is upgraded, the ACL no longer matches and macOS raises a GUI
    authorization prompt -- which, from a launchd job, is an invisible dialog
    and a hung run. That is a silent failure dressed as a quiet one, and this
    whole tool exists to avoid exactly that.
  * The durable secret is a cookie jar (a JSON blob), not a password. Stuffing
    it into a Keychain password slot loses every benefit of the Keychain.
  * On a single-user FileVault Mac, anyone who can read this directory as your
    uid can also read unlocked Keychain items from a Python process.

All secret I/O goes through this module, so switching to `keyring` later is a
small, local change.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import STATE_DIR, TOKEN_SKEW_SECONDS
from .oidc import decode_jwt_unverified

COOKIES_PATH = STATE_DIR / "cookies.json"
TOKEN_PATH = STATE_DIR / "token.json"
STATUS_PATH = STATE_DIR / "status.json"
SEEN_PATH = STATE_DIR / "seen.json"
PROFILE_PATH = STATE_DIR / "profile.md"
DIGEST_PATH = STATE_DIR / "digest.md"
LOCK_PATH = STATE_DIR / "run.lock"


def ensure_state_dir() -> Path:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(STATE_DIR, 0o700)
    return STATE_DIR


def atomic_write_json(path: Path, obj: Any, *, mode: int = 0o600) -> None:
    """Write JSON via a temp file + rename, so a crash never leaves a half file."""
    ensure_state_dir()
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, ensure_ascii=False)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def read_json(path: Path) -> Any | None:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


@dataclass
class TokenBundle:
    access_token: str
    expires_at: float
    obtained_at: float
    id_token: str | None = None
    claims: dict = field(default_factory=dict)

    @classmethod
    def from_implicit(cls, access_token: str, expires_in: int | None, id_token: str | None) -> "TokenBundle":
        now = time.time()
        try:
            claims = decode_jwt_unverified(access_token)
        except (ValueError, KeyError):
            claims = {}
        # Prefer the token's own `exp` over the reported expires_in.
        exp = claims.get("exp")
        if isinstance(exp, (int, float)):
            expires_at = float(exp)
        elif expires_in:
            expires_at = now + float(expires_in)
        else:
            expires_at = now + 300.0  # unknown: assume short, re-auth is cheap
        return cls(access_token, expires_at, now, id_token, claims)

    def seconds_remaining(self, now: float | None = None) -> float:
        return self.expires_at - (now if now is not None else time.time())

    def is_usable(self, skew: float = TOKEN_SKEW_SECONDS) -> bool:
        return self.seconds_remaining() > skew

    def to_dict(self) -> dict:
        return {
            "access_token": self.access_token,
            "expires_at": self.expires_at,
            "obtained_at": self.obtained_at,
            "id_token": self.id_token,
            "claims": self.claims,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TokenBundle":
        return cls(
            access_token=d["access_token"],
            expires_at=float(d["expires_at"]),
            obtained_at=float(d.get("obtained_at", 0.0)),
            id_token=d.get("id_token"),
            claims=d.get("claims") or {},
        )


def load_token() -> TokenBundle | None:
    d = read_json(TOKEN_PATH)
    if not isinstance(d, dict) or "access_token" not in d:
        return None
    try:
        return TokenBundle.from_dict(d)
    except (KeyError, TypeError, ValueError):
        return None


def save_token(tb: TokenBundle) -> None:
    atomic_write_json(TOKEN_PATH, tb.to_dict())


def clear_token() -> None:
    TOKEN_PATH.unlink(missing_ok=True)


# --- cookies -----------------------------------------------------------------
# Stored in Playwright's storage_state shape so a jar can round-trip between the
# headed login browser and the headless httpx runs without a lossy conversion.


def load_cookie_state() -> dict | None:
    d = read_json(COOKIES_PATH)
    return d if isinstance(d, dict) and "cookies" in d else None


def save_cookie_state(state: dict) -> None:
    atomic_write_json(COOKIES_PATH, {"cookies": state.get("cookies", []), "origins": []})


def cookies_for_httpx(state: dict | None) -> dict[str, str]:
    """Flatten a storage_state jar into the name->value mapping httpx wants.

    Only cookies on the auth host matter for silent renew; sending the portal's
    own cookies to the IdP would be pointless and slightly rude.
    """
    if not state:
        return {}
    out: dict[str, str] = {}
    for c in state.get("cookies", []):
        domain = (c.get("domain") or "").lstrip(".")
        if domain.endswith("vigilo-oas.no"):
            out[c["name"]] = c["value"]
    return out


def cookie_report(state: dict | None) -> list[dict]:
    """Cookie metadata with values redacted -- safe to print or log."""
    if not state:
        return []
    report = []
    for c in state.get("cookies", []):
        expires = c.get("expires", -1)
        report.append(
            {
                "name": c.get("name"),
                "domain": c.get("domain"),
                "expires": expires,
                "persistent": expires not in (-1, None) and expires > 0,
                "httpOnly": c.get("httpOnly"),
                "secure": c.get("secure"),
                "value_len": len(c.get("value") or ""),
            }
        )
    return report
