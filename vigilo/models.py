"""Normalized shapes, confirmed against the live API.

The thread list is the primary data source: each item carries `lastMessage`
with the full body, so triage never needs a per-thread fetch. With ~540 threads
per child that distinction is the difference between one request and hundreds.

Note `/children/my` returns fødselsnummer and home addresses. We deliberately
drop those on the way in -- they are never needed, and anything we keep can end
up in a state file or a prompt.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

# Fields from /children/my that we refuse to carry around.
_SENSITIVE = {"socialSecurityNumber", "residentialAddress", "contactInformation"}


def _scrub(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in _SENSITIVE}


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _person_name(d: Any) -> str | None:
    if not isinstance(d, dict):
        return str(d) if d else None
    name = " ".join(str(x) for x in (d.get("firstName"), d.get("lastName")) if x).strip()
    return name or d.get("alias") or None


@dataclass
class Child:
    id: str
    name: str
    unit: str | None = None
    group: str | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_api(cls, d: dict) -> "Child":
        units = d.get("organizationalUnits") or []
        unit = units[0] if units else {}
        groups = unit.get("groups") or []
        return cls(
            id=str(d.get("id") or ""),
            name=_person_name(d) or "(ukjent)",
            unit=unit.get("name"),
            group=(groups[0].get("name") if groups else None),
            raw=_scrub(d),
        )

    @property
    def label(self) -> str:
        bits = [self.name]
        if self.unit:
            bits.append(self.unit + (f" {self.group}" if self.group else ""))
        return " — ".join(bits)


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
    unread: bool = True
    raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_thread(cls, t: dict, *, child_id: str | None, child_name: str | None) -> "Message":
        """Build from a thread-list item, using its embedded lastMessage."""
        lm = t.get("lastMessage") or {}
        return cls(
            id=str(lm.get("id") or t.get("messageThreadId") or ""),
            thread_id=str(t.get("messageThreadId") or ""),
            child_id=child_id,
            child_name=child_name,
            title=t.get("title"),
            body=str(lm.get("body") or ""),
            sender=_person_name(lm.get("sender") or t.get("sender")),
            sent_at=_parse_ts(lm.get("createdAt") or t.get("createdAt")),
            has_attachments=bool(t.get("hasAttachments")),
            unread=not t.get("isRead", True) or bool(t.get("numberOfUnreadMessages")),
            raw={},
        )

    @classmethod
    def from_api(cls, d: dict, *, thread_id: str, title: str | None,
                 child_id: str | None, child_name: str | None) -> "Message":
        """Build from a message inside a full thread fetch."""
        return cls(
            id=str(d.get("id") or ""),
            thread_id=thread_id,
            child_id=child_id,
            child_name=child_name,
            title=title,
            body=str(d.get("body") or ""),
            sender=_person_name(d.get("sender")),
            sent_at=_parse_ts(d.get("createdAt")),
            has_attachments=bool(d.get("attachments")),
            raw={},
        )


@dataclass
class ThreadSummary:
    id: str
    title: str | None
    child_id: str | None
    sender: str | None = None
    created_at: datetime | None = None
    unread_count: int = 0
    is_read: bool = True
    has_attachments: bool = False
    raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_api(cls, d: dict, *, child_id: str | None = None) -> "ThreadSummary":
        return cls(
            id=str(d.get("messageThreadId") or ""),
            title=d.get("title"),
            child_id=child_id,
            sender=_person_name(d.get("sender")),
            created_at=_parse_ts(d.get("createdAt")),
            unread_count=int(d.get("numberOfUnreadMessages") or 0),
            is_read=bool(d.get("isRead", True)),
            has_attachments=bool(d.get("hasAttachments")),
            raw=d,
        )

    @property
    def unread(self) -> bool:
        return not self.is_read or self.unread_count > 0
