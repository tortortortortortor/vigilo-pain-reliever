"""The anti-quiet-failure state machine.

Three independent guards, because any one of them can be defeated:

  1. Typed errors  -- an auth failure can never be rendered as "nothing new".
  2. Staleness     -- if no run has succeeded in MAX_QUIET_HOURS, shout,
                      regardless of what the current run believes.
  3. Canary        -- a successful auth must see at least one child, and the
                      count must not silently shrink. Zero children is an
                      anomaly to escalate, never a quiet success.

status.json is deliberately world-readable and secret-free, so it can be tailed.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field

from .config import MAX_QUIET_HOURS
from .storage import STATUS_PATH, atomic_write_json, read_json


@dataclass
class Status:
    state: str = "unknown"  # ok | needs_human | transient | drift | unknown
    last_success_ts: float | None = None
    last_attempt_ts: float = 0.0
    consecutive_failures: int = 0
    children_seen: int | None = None
    message: str = ""
    history: list[dict] = field(default_factory=list)


def load() -> Status:
    d = read_json(STATUS_PATH)
    if not isinstance(d, dict):
        return Status()
    known = {f for f in Status.__dataclass_fields__}
    return Status(**{k: v for k, v in d.items() if k in known})


def _save(s: Status) -> None:
    s.history = s.history[-30:]
    atomic_write_json(STATUS_PATH, asdict(s), mode=0o644)


def record_success(children_seen: int, message: str = "") -> Status:
    s = load()
    now = time.time()
    s.state = "ok"
    s.last_success_ts = now
    s.last_attempt_ts = now
    s.consecutive_failures = 0
    s.children_seen = children_seen
    s.message = message
    s.history.append({"ts": now, "state": "ok", "children": children_seen})
    _save(s)
    return s


def record_login() -> Status:
    """A successful interactive login clears the failure state.

    It does not set last_success_ts -- that means "a successful check", and no
    messages have been fetched yet. But leaving the state at needs_human would
    have `vigilo` warning about a session we just renewed.
    """
    s = load()
    now = time.time()
    s.state = "ok"
    s.last_attempt_ts = now
    s.consecutive_failures = 0
    s.message = "logged in"
    s.history.append({"ts": now, "state": "login"})
    _save(s)
    return s


def record_failure(kind: str, message: str) -> Status:
    s = load()
    now = time.time()
    s.state = kind
    s.last_attempt_ts = now
    s.consecutive_failures += 1
    s.message = message
    s.history.append({"ts": now, "state": kind, "message": message[:200]})
    _save(s)
    return s


def staleness_hours(s: Status | None = None) -> float | None:
    s = s or load()
    if not s.last_success_ts:
        return None
    return (time.time() - s.last_success_ts) / 3600.0


def should_escalate(max_quiet_hours: float = MAX_QUIET_HOURS) -> bool:
    """True when silence has gone on long enough that it is probably a fault."""
    s = load()
    if s.state in ("needs_human", "drift"):
        return True
    stale = staleness_hours(s)
    if stale is None:
        return s.consecutive_failures > 0
    return stale > max_quiet_hours


def check_canary(children_seen: int) -> str | None:
    """Return a warning if this run's child count looks wrong."""
    s = load()
    if children_seen == 0:
        return "Vigilo returned zero children - treating as a fault, not an empty inbox"
    if s.children_seen and children_seen < s.children_seen:
        return f"child count dropped from {s.children_seen} to {children_seen}"
    return None
