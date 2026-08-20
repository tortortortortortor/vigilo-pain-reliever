"""Read-only client for the Vigilo web BFF.

There is exactly one request primitive, `_get`, and there is deliberately no
_post/_put/_delete. That is a safety property, not a style choice: the BFF
exposes `PUT /message-threads/{id}/read-status`, and calling it would silently
mark the human's own inbox as read -- destroying the very signal they rely on.
The absence of a write primitive makes that unreachable and reviewable.

It is also why we do not scrape the SPA's DOM: rendering a thread in the real
app fires that PUT as a side effect.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from .config import API_ROOT, USER_AGENT
from .errors import TokenRejected, TransientNetworkError
from .models import Child, Message, ThreadSummary
from .storage import TokenBundle


class VigiloClient:
    def __init__(self, token: TokenBundle, *, api_root: str = API_ROOT,
                 http: httpx.Client | None = None) -> None:
        self.token = token
        self.api_root = api_root.rstrip("/")
        self._http = http or httpx.Client(
            headers={
                "authorization": f"Bearer {token.access_token}",
                "user-agent": USER_AGENT,
                "accept": "application/json",
                "accept-language": "nb-NO,nb;q=0.9",
            },
            timeout=30,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "VigiloClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _get(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        """The only request primitive in this class. Read the module docstring."""
        url = f"{self.api_root}{path}"
        try:
            resp = self._http.get(url, params=dict(params) if params else None)
        except httpx.HTTPError as exc:
            raise TransientNetworkError(f"GET {path} failed: {exc}") from exc

        if resp.status_code == 401:
            raise TokenRejected(
                f"GET {path} returned 401 with a token we believed was valid "
                "- expiry accounting or token audience is wrong"
            )
        if resp.status_code == 429 or resp.status_code >= 500:
            raise TransientNetworkError(f"GET {path} returned {resp.status_code}")
        resp.raise_for_status()
        if not resp.content:
            return None
        return resp.json()

    # --- reads ---------------------------------------------------------------

    def children(self) -> list[Child]:
        data = self._get("/children/my") or []
        if isinstance(data, dict):
            data = data.get("children") or data.get("items") or []
        return [Child.from_api(d) for d in data]

    def children_counters(self) -> Any:
        return self._get("/children-counters")

    def message_threads(
        self,
        child_ids: Sequence[str],
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        include_after_school: bool = False,
    ) -> list[ThreadSummary]:
        params: dict[str, Any] = {
            "childIds": list(child_ids),
            "includeAfterSchoolMessages": str(include_after_school).lower(),
        }
        if start_date:
            params["startDate"] = start_date
        if end_date:
            params["endDate"] = end_date
        data = self._get("/message-threads", params) or []
        if isinstance(data, dict):
            data = data.get("messageThreads") or data.get("items") or data.get("threads") or []
        return [ThreadSummary.from_api(d) for d in data]

    def message_thread(self, thread_id: str, *, child_person_id: str | None = None,
                       title: str | None = None, child_name: str | None = None) -> list[Message]:
        params = {"childPersonId": child_person_id} if child_person_id else None
        data = self._get(f"/message-threads/{thread_id}", params) or {}
        raw_messages = data.get("messages") if isinstance(data, dict) else data
        if not isinstance(raw_messages, list):
            raw_messages = []
        resolved_title = title or (data.get("title") if isinstance(data, dict) else None)
        return [
            Message.from_api(
                m, thread_id=thread_id, title=resolved_title,
                child_id=child_person_id, child_name=child_name,
            )
            for m in raw_messages
        ]
