"""Digest rendering and the one notification.

The design constraint is the whole point of the tool: exactly one notification
per run, only when something actually needs the human, and none at all when
nothing does. The detail lives in the digest, which they read when they choose to.
"""

from __future__ import annotations

import subprocess
from collections import defaultdict
from datetime import datetime

from .models import Message
from .storage import DIGEST_PATH, atomic_write_json  # noqa: F401  (path re-export)
from .triage import Verdict

_LABEL = {"act": "TRENGER DEG", "note": "verdt å vite", "ignore": "støy"}

# Formatted by hand rather than via `locale`, which needs a system locale to be
# installed and silently falls back to English when it is not.
_DAYS = ("mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag")
_DAYS_SHORT = ("man", "tir", "ons", "tor", "fre", "lør", "søn")
_MONTHS = ("januar", "februar", "mars", "april", "mai", "juni",
           "juli", "august", "september", "oktober", "november", "desember")


def _fmt_header(dt: datetime) -> str:
    return f"{_DAYS[dt.weekday()]} {dt.day}. {_MONTHS[dt.month - 1]} {dt:%H:%M}"


def _fmt_when(dt: datetime | None) -> str:
    if not dt:
        return "ukjent tid"
    local = dt.astimezone()
    return f"{_DAYS_SHORT[local.weekday()]} {local:%d.%m %H:%M}"


def render_digest(messages: list[Message], verdicts: list[Verdict],
                  *, warning: str | None = None) -> str:
    by_id = {v.id: v for v in verdicts}
    ranked = {"act": 0, "note": 1, "ignore": 2}

    lines: list[str] = [f"# Vigilo — {_fmt_header(datetime.now().astimezone())}", ""]
    if warning:
        lines += [f"> ⚠️  {warning}", ""]

    interesting = [m for m in messages if by_id.get(m.id, Verdict(m.id, "note")).verdict != "ignore"]
    if not interesting:
        lines += ["Ingenting som trenger deg.", ""]
    else:
        per_child: dict[str, list[Message]] = defaultdict(list)
        for m in interesting:
            per_child[m.child_name or "Ukjent"].append(m)

        for child, items in sorted(per_child.items()):
            lines += [f"## {child}", ""]
            items.sort(key=lambda m: ranked[by_id.get(m.id, Verdict(m.id, "note")).verdict])
            for m in items:
                v = by_id.get(m.id, Verdict(m.id, "note"))
                head = f"### [{_LABEL[v.verdict]}] {m.title or '(uten tittel)'}"
                lines.append(head)
                meta = f"_{_fmt_when(m.sent_at)}_"
                if m.sender:
                    meta += f" · {m.sender}"
                if v.deadline:
                    meta += f" · **frist {v.deadline}**"
                lines += [meta, ""]
                if v.why:
                    lines += [f"> {v.why}", ""]
                body = (m.body or "").strip()
                if len(body) > 600:
                    body = body[:600].rstrip() + " …"
                lines += [body, ""]

    ignored = len(messages) - len(interesting)
    if ignored:
        lines += [f"_{ignored} melding(er) vurdert som støy._", ""]
    return "\n".join(lines)


def write_digest(text: str) -> None:
    DIGEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    DIGEST_PATH.write_text(text, encoding="utf-8")
    DIGEST_PATH.chmod(0o600)


def _osascript_notify(title: str, message: str, subtitle: str | None = None) -> None:
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    script = f'display notification "{esc(message)}" with title "{esc(title)}"'
    if subtitle:
        script += f' subtitle "{esc(subtitle)}"'
    try:
        subprocess.run(["osascript", "-e", script], check=False, capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        pass  # a failed notification must never take down the run


def notify_summary(verdicts: list[Verdict]) -> bool:
    """Fire at most one notification. Returns True if one was sent."""
    acts = sum(1 for v in verdicts if v.verdict == "act")
    notes = sum(1 for v in verdicts if v.verdict == "note")
    if not acts and not notes:
        return False

    if acts:
        title = f"Vigilo: {acts} sak{'er' if acts != 1 else ''} trenger deg"
    else:
        title = f"Vigilo: {notes} ny beskjed{'er' if notes != 1 else ''}"
    subtitle = f"{notes} til verdt å vite" if acts and notes else None
    _osascript_notify(title, "Kjør `vigilo` for detaljer", subtitle)
    return True


def notify_problem(message: str) -> None:
    """Used when the tool itself is broken. Silence would be the wrong answer."""
    _osascript_notify("Vigilo", message)
