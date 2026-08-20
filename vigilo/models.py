"""Normalized shapes, so triage and rendering never touch Vigilo's field names.

The exact JSON is confirmed on the first real login (`vigilo discover`); these
readers are deliberately tolerant of key-name variation between the web BFF and
the app gateway, which use overlapping but not identical names.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def _first(d: dict, *keys: str, default: Any = None) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / (1000 if value > 1e11 else 1), tz=timezone.utc)
    try:
        text = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


@dataclass
class Child:
    id: str
    name: str
    unit: str | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_api(cls, d: dict) -> "Child":
        name = _first(d, "fullName", "name", "displayName")
        if not name:
            first = _first(d, "firstName", default="")
            last = _first(d, "lastName", default="")
            name = f"{first} {last}".strip() or "(ukjent)"
        return cls(
            id=str(_first(d, "personId", "id", "childPersonId", "childId", default="")),
            name=name,
            unit=_first(d, "organizationalUnitName", "organizationalUnit", "unitName", "schoolName"),
            raw=d,
        )


@dataclass
class Message:
    id: str
    thread_id: str
    child_id: str | None
    child_name: str | None
    title: str | None
    body: str
    sender: str | None
    sent_at: datetime | None
    has_attachments: bool = False
    raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_api(cls, d: dict, *, thread_id: str, title: str | None,
                 child_id: str | None, child_name: str | None) -> "Message":
        sender = _first(d, "senderName", "sender", "createdBy")
        if isinstance(sender, dict):
            sender = " ".join(
                str(x) for x in (sender.get("firstName"), sender.get("lastName")) if x
            ).strip() or None
        attachments = _first(d, "attachments", default=[]) or []
        return cls(
            id=str(_first(d, "uid", "id", "messageId", default="")),
            thread_id=thread_id,
            child_id=child_id,
            child_name=child_name,
            title=title,
            body=str(_first(d, "body", "text", "content", default="")),
            sender=sender,
            sent_at=_parse_ts(_first(d, "timeCreated", "createdAt", "sentAt", "created")),
            has_attachments=bool(attachments),
            raw=d,
        )


@dataclass
class ThreadSummary:
    id: str
    title: str | None
    child_id: str | None
    unit: str | None = None
    last_activity: datetime | None = None
    unread: bool = False
    raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_api(cls, d: dict) -> "ThreadSummary":
        unit = _first(d, "organizationalUnit", "organizationalUnitName", "unitName")
        if isinstance(unit, dict):
            unit = _first(unit, "name", "displayName")
        return cls(
            id=str(_first(d, "threadUid", "uid", "id", "messageThreadId", default="")),
            title=_first(d, "title", "subject", "name"),
            child_id=(str(v) if (v := _first(d, "childPersonId", "childId", "personId")) else None),
            unit=unit,
            last_activity=_parse_ts(
                _first(d, "lastMessageTime", "lastActivity", "timeCreated", "updatedAt")
            ),
            unread=bool(_first(d, "unread", "isUnread", "hasUnreadMessages", default=False)),
            raw=d,
        )
