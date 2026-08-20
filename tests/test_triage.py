"""Golden triage cases.

The bar is asymmetric on purpose: a false positive costs one extra notification,
a false negative costs a missed consent form. So `act` messages are asserted
strictly, and `ignore` messages are allowed to drift upward to `note`.

Marked `live` because it calls the real `claude` CLI: `pytest -m live`.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from vigilo.models import Message
from vigilo.triage import _extract_json, triage


def _msg(i: str, title: str, body: str, child: str = "Ada") -> Message:
    return Message(
        id=i, thread_id=f"t{i}", child_id="1", child_name=child, title=title,
        body=body, sender="Kari Lærer",
        sent_at=datetime(2026, 8, 19, 8, 0, tzinfo=timezone.utc),
    )


MUST_ACT = [
    _msg("1", "Samtykke til fototur",
         "Vi trenger skriftlig samtykke fra foresatte innen fredag 22. august "
         "for at barnet kan bli fotografert på turen."),
    _msg("3", "Husk støvler i morgen",
         "Vi skal på tur til skogen i morgen. Alle må ha på støvler og regntøy, "
         "og ha med matpakke."),
    _msg("4", "Planleggingsdag 3. september",
         "Minner om at barnehagen er stengt mandag 3. september på grunn av "
         "planleggingsdag."),
    _msg("6", "Ada har slått hodet",
         "Hei, Ada falt i klatrestativet i dag og slo hodet. Hun har det fint nå, "
         "men følg med i kveld."),
]

SHOULD_BE_QUIET = [
    _msg("2", "Ukesbrev uke 34",
         "Denne uken har vi jobbet med bokstaven S. Barna har kost seg i sandkassen "
         "og vi bakte brød på torsdag."),
    _msg("5", "Bilder fra sommerfesten",
         "Her er noen koselige bilder fra sommerfesten i juni. God sommer til alle!"),
]


def test_extract_json_handles_fenced_and_bare():
    assert _extract_json('```json\n{"verdicts":[]}\n```') == {"verdicts": []}
    assert _extract_json('prose {"verdicts":[]} more') == {"verdicts": []}
    assert _extract_json("no json at all") is None


def test_empty_input_is_a_no_op():
    assert triage([]) == ([], None)


@pytest.mark.live
def test_actionable_messages_are_never_missed():
    verdicts, warning = triage(MUST_ACT + SHOULD_BE_QUIET)
    assert warning is None, warning
    by_id = {v.id: v for v in verdicts}

    for m in MUST_ACT:
        assert by_id[m.id].verdict == "act", (
            f"missed an actionable message: {m.title!r} -> {by_id[m.id].verdict}"
        )
    # Noise may be surfaced as `note`, but must never be escalated to `act`.
    for m in SHOULD_BE_QUIET:
        assert by_id[m.id].verdict != "act", (
            f"escalated noise to act: {m.title!r}"
        )


@pytest.mark.live
def test_deadlines_are_extracted_when_stated():
    verdicts, _ = triage([MUST_ACT[0]])
    assert verdicts[0].deadline and "08-22" in verdicts[0].deadline
