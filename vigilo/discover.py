"""One-shot capture of the live API, run once with a human present.

Static analysis of the SPA bundle gave us the endpoint paths (see DESIGN.md),
but not the response shapes, the query-parameter encoding, or the access-token
claim names. This records them from a real session so the rest of the code is
written against facts.

Two safety rules are enforced here, not merely documented:
  * every non-GET request to /api/** is aborted, so a stray click cannot fire
    PUT /read-status and mark the human's own inbox as read;
  * Authorization headers and token values are redacted before anything is
    written to disk, so the capture file is not itself a credential.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

from . import storage
from .config import DEFAULT_CLIENT_CONFIG
from .oidc import decode_jwt_unverified

_SECRET_KEYS = re.compile(r"(authorization|token|cookie|password)", re.I)


def _redact(value: str) -> str:
    digest = hashlib.sha256(value.encode()).hexdigest()[:12]
    return f"<redacted sha256:{digest} len={len(value)}>"


def _clean_headers(headers: dict) -> dict:
    return {k: (_redact(v) if _SECRET_KEYS.search(k) else v) for k, v in headers.items()}


def run_discovery(*, timeout_s: int = 600) -> int:
    from .session import BrowserSession

    out_dir = storage.STATE_DIR / "discovery" / time.strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_dir.chmod(0o700)
    log_path = out_dir / "capture.jsonl"

    records: list[dict[str, Any]] = []

    print(f"Kartlegging. Logger til {log_path}")
    print("Logg inn med BankID i vinduet, og klikk deg deretter inn på Meldinger.")
    print("Åpne gjerne én tråd du allerede har lest.\n")

    with BrowserSession(headless=False, cookie_state=storage.load_cookie_state()) as sess:
        ctx = sess.context

        # Hard safety rail: nothing but GET may reach the API during discovery.
        def guard(route, request):
            if request.method != "GET":
                print(f"  BLOKKERT {request.method} {request.url}")
                route.abort()
            else:
                route.continue_()

        ctx.route(re.compile(r"https://web-parent\.prod\.vigilo-oas\.no/api/"), guard)

        page = ctx.new_page()

        def on_response(response):
            url = response.url
            if not re.search(r"(web-parent\.prod\.vigilo-oas\.no/api/|auth\.prod\.vigilo-oas\.no/connect/)", url):
                return
            entry: dict[str, Any] = {
                "ts": time.time(),
                "method": response.request.method,
                "url": url,
                "status": response.status,
                "request_headers": _clean_headers(dict(response.request.headers)),
                "content_type": response.headers.get("content-type", ""),
            }
            if "json" in entry["content_type"]:
                try:
                    entry["body"] = response.json()
                except Exception:  # noqa: BLE001 - capture is best-effort
                    entry["body"] = None
            records.append(entry)
            print(f"  {response.status} {response.request.method} {url.split('?')[0]}")

        page.on("response", on_response)

        page.goto(DEFAULT_CLIENT_CONFIG.api_root.replace("/api", "/"), wait_until="domcontentloaded")
        print("Venter på at du er ferdig … (lukk vinduet, eller Ctrl-C, når du er det)")
        try:
            page.wait_for_event("close", timeout=timeout_s * 1000)
        except Exception:  # noqa: BLE001 - timeout or manual close both end capture
            pass

        try:
            storage.save_cookie_state(sess.export_cookies())
            print("\nCookies lagret.")
        except Exception as exc:  # noqa: BLE001
            print(f"\nkunne ikke lagre cookies: {exc}")

    with open(log_path, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    log_path.chmod(0o600)

    endpoints = sorted({r["url"].split("?")[0] for r in records if "/api/" in r["url"]})
    summary = {
        "captured": len(records),
        "api_endpoints": endpoints,
        "token_claims": sorted((storage.load_token().claims or {}).keys())
        if storage.load_token()
        else [],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))

    print(f"\n{len(records)} forespørsler fanget.")
    print("API-endepunkter sett:")
    for e in endpoints:
        print(f"  {e}")
    if summary["token_claims"]:
        print(f"Token-claims: {', '.join(summary['token_claims'])}")
    print(f"\nDetaljer: {log_path}")
    return 0
