"""Relevance judging.

Shells out to the `claude` CLI rather than the HTTP API, because this machine
already has Claude Code authenticated and provisioning a separate API key would
be one more credential to rotate and leak.

The prompt is assembled from profile.md, which the human owns. That file is the
tuning surface: when triage gets something wrong the fix is to edit the profile,
not the code.

The failure mode is chosen deliberately. If the model's output cannot be parsed
we mark everything `note` -- surfaced but unjudged -- never `ignore`. Being
noisy is recoverable; silently swallowing a consent form is not.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass

from .models import Message
from .storage import PROFILE_PATH

VERDICTS = ("act", "note", "ignore")

DEFAULT_PROFILE = """\
# Triage-profil

Rediger denne filen for å justere hva som regnes som viktig.
Den sendes til Claude sammen med hver nye melding.

## Barna
<!-- Navn, alder, skole/barnehage, avdeling/klasse. Fyll inn: -->
- (navn) — (skole/barnehage), (klasse/avdeling)

## Dette må jeg vite om (verdict: act)
- Noe som krever svar, samtykke, påmelding eller signatur
- Frister og betaling
- Endringer i henting/levering, stengt dag, planleggingsdag
- Sykdom, skade, smitte, eller noe som gjelder mitt barn spesifikt
- «Ta med ...» til i morgen eller denne uken

## Greit å vite, men haster ikke (verdict: note)
- Turer og aktiviteter uten krav om handling
- Beskjeder som gjelder hele gruppen og bare er informasjon

## Støy (verdict: ignore)
- Ukesbrev og månedsbrev uten frister
- Referater og oppsummeringer av hva de har gjort
- Hyggelige bilder og generell informasjon
"""

SYSTEM = """\
Du hjelper en travel forelder med å sortere meldinger fra Vigilo \
(skole/barnehage/SFO). Du får en profil som beskriver hva som er viktig, og en \
liste med nye meldinger.

For hver melding, gi nøyaktig ett av disse:
  "act"    - krever en handling fra forelderen (svar, samtykke, frist, ta med noe,
             eller gjelder dette barnet spesifikt)
  "note"   - verdt å vite, men ingen handling kreves
  "ignore" - ren informasjon eller støy

Vær heller for inkluderende enn for streng: en oversett frist er mye verre enn \
en unødvendig varsling.

Svar KUN med JSON, ingen forklaring rundt, på dette formatet:
{"verdicts": [{"id": "<melding-id>", "verdict": "act|note|ignore", \
"why": "<kort begrunnelse på norsk>", "deadline": "<dato eller null>"}]}
"""


@dataclass
class Verdict:
    id: str
    verdict: str
    why: str = ""
    deadline: str | None = None


def ensure_profile() -> str:
    if not PROFILE_PATH.exists():
        PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
        PROFILE_PATH.write_text(DEFAULT_PROFILE, encoding="utf-8")
        PROFILE_PATH.chmod(0o600)
    return PROFILE_PATH.read_text(encoding="utf-8")


def _payload(messages: list[Message]) -> str:
    return json.dumps(
        [
            {
                "id": m.id,
                "barn": m.child_name,
                "tittel": m.title,
                "avsender": m.sender,
                "dato": m.sent_at.isoformat() if m.sent_at else None,
                "tekst": (m.body or "")[:4000],
                "vedlegg": m.has_attachments,
            }
            for m in messages
        ],
        ensure_ascii=False,
        indent=1,
    )


def _extract_json(text: str) -> dict | None:
    """Pull the JSON object out of the model's reply, fenced or bare."""
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = [fenced.group(1)] if fenced else []
    brace = text.find("{")
    if brace != -1:
        candidates.append(text[brace : text.rfind("}") + 1])
    for c in candidates:
        try:
            parsed = json.loads(c)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def _run_claude(prompt: str, *, model: str, timeout: int) -> str:
    exe = shutil.which("claude")
    if not exe:
        raise FileNotFoundError("the `claude` CLI is not on PATH")
    proc = subprocess.run(
        [exe, "-p", "--output-format", "json", "--model", model],
        input=prompt,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"claude exited {proc.returncode}: {proc.stderr.strip()[:400]}")
    # `--output-format json` wraps the reply in an envelope; unwrap if present.
    try:
        envelope = json.loads(proc.stdout)
        if isinstance(envelope, dict) and "result" in envelope:
            return str(envelope["result"])
    except json.JSONDecodeError:
        pass
    return proc.stdout


def triage(messages: list[Message], *, model: str = "claude-opus-5",
           timeout: int = 180) -> tuple[list[Verdict], str | None]:
    """Judge messages. Returns (verdicts, warning).

    `warning` is non-None when judging failed and we fell back to `note`, so the
    caller can surface that rather than pretending the triage was authoritative.
    """
    if not messages:
        return [], None

    profile = ensure_profile()
    prompt = f"{SYSTEM}\n\n--- PROFIL ---\n{profile}\n\n--- NYE MELDINGER ---\n{_payload(messages)}"

    try:
        reply = _run_claude(prompt, model=model, timeout=timeout)
    except (FileNotFoundError, RuntimeError, subprocess.TimeoutExpired) as exc:
        return (
            [Verdict(m.id, "note", "ikke vurdert - triage feilet") for m in messages],
            f"triage failed ({exc}); surfacing all {len(messages)} messages unjudged",
        )

    parsed = _extract_json(reply)
    if not parsed or not isinstance(parsed.get("verdicts"), list):
        return (
            [Verdict(m.id, "note", "ikke vurdert - uleselig svar") for m in messages],
            f"triage output was unparseable; surfacing all {len(messages)} messages unjudged",
        )

    by_id = {str(v.get("id")): v for v in parsed["verdicts"] if isinstance(v, dict)}
    out: list[Verdict] = []
    missing = 0
    for m in messages:
        v = by_id.get(m.id)
        if not v or v.get("verdict") not in VERDICTS:
            missing += 1
            out.append(Verdict(m.id, "note", "ikke vurdert"))
            continue
        deadline = v.get("deadline")
        out.append(
            Verdict(
                m.id,
                str(v["verdict"]),
                str(v.get("why") or ""),
                None if deadline in (None, "", "null") else str(deadline),
            )
        )
    warning = f"{missing} of {len(messages)} messages came back unjudged" if missing else None
    return out, warning
