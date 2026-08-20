"""Which messages we have already shown, and what we decided about them.

Keeping verdicts means a message is judged once, not once per run -- and it
means a re-run shows the same answer rather than re-rolling the dice.
"""

from __future__ import annotations

import time

from .storage import SEEN_PATH, atomic_write_json, read_json
from .triage import Verdict


def load() -> dict:
    d = read_json(SEEN_PATH)
    return d if isinstance(d, dict) else {"messages": {}}


def save(d: dict) -> None:
    atomic_write_json(SEEN_PATH, d)


def unseen_ids(state: dict, ids: list[str]) -> list[str]:
    known = state.get("messages", {})
    return [i for i in ids if i not in known]


def record(state: dict, verdicts: list[Verdict]) -> dict:
    msgs = state.setdefault("messages", {})
    now = time.time()
    for v in verdicts:
        msgs[v.id] = {"verdict": v.verdict, "why": v.why, "deadline": v.deadline, "ts": now}
    return state


def verdicts_for(state: dict, ids: list[str]) -> list[Verdict]:
    msgs = state.get("messages", {})
    out = []
    for i in ids:
        d = msgs.get(i)
        if d:
            out.append(Verdict(i, d.get("verdict", "note"), d.get("why", ""), d.get("deadline")))
    return out
