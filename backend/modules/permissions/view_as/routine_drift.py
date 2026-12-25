"""Which drift is confirmed data doing its job, and which a person should look at.

Somebody already confirmed the sheets and rules that decide who opens what. When
one of them gives a coach one more athlete, asking an administrator to accept
the result asks them to approve the same thing again, for every row, for good.
So drift is accepted by itself when all of this holds:

* every record that moved was moved by a recorded change to a link, a record or
  a value the rules read, and no access rule was edited in the same window;
* it is few records, counted with everything accepted this way for the persona
  and kind of record in the last seven days, or since a person last accepted
  one: at most ``FEW`` or a tenth of what it opened, never more than it opened
  nor more than ``MOST``;
* the persona keeps at least half of what it opened, and does not open a kind of
  record for the first time;
* the check before this one listed the same records, so nothing half applied is
  accepted.

Anything else still fails the check, alerts, and waits for a person: a move
nothing recorded explains, a rule edited outside an approved change, or a sheet
that moves far more than usual. Expectations are enforced whatever moved.

Records are never held back here. Access already follows the data; this only
decides whether anybody is asked about it.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

# This many records moving in a week is ordinary for a persona that opens as many.
FEW = 10
# Above that, one in this many of the records it opened, up to MOST.
SHARE = 10
MOST = 100
# How long the Checks screen lists what was accepted this way.
LISTED_FOR = timedelta(days=7)
MOST_LISTED = 200
_RELATIONSHIP = "relationship"

Moved = dict[str, Any]
Listed = list[dict[str, Any]]


def _usual_size(item: Moved, before: dict[str, Any], now: dict[str, Any], already: int) -> bool:
    opened, lost = int(before["count"]), len(item["lost"])
    moved = already + len(item["gained"]) + lost
    limit = min(max(FEW, opened // SHARE), opened, MOST)
    return now["count"] > 0 and moved <= limit and lost * 2 <= opened


def _already(previous: Listed, pid: str, group: str, accepted: dict[str, Any]) -> int:
    """How many records were accepted without a person since one last looked, this week."""
    looked = accepted.get("accepted_at")
    return sum(
        item["gained"] + item["lost"]
        for item in previous
        if (item["persona_id"], item["group"]) == (pid, group)
        and (looked is None or datetime.fromisoformat(item["at"]) > datetime.fromisoformat(looked))
    )


def seen_before(item: Moved, previous: dict[str, Any] | None) -> bool:
    """Whether the last check listed every record of this drift, moved the same way."""
    last = previous or {}
    return any(
        (other["persona_id"], other["group"]) == (item["persona_id"], item["group"])
        and set(item["gained"]) <= set(other["gained"])
        and set(item["lost"]) <= set(other["lost"])
        for other in (*last.get("drift", []), *(last.get("confirming") or {}).get("drift", []))
    )


def _by_data(item: Moved, rid: str) -> bool:
    return bool((item.get("explanations") or {}).get(rid, {}).get("moved_by_data"))


def _endpoints(
    session: Session, project_id: uuid.UUID, ids: set[str]
) -> dict[str, tuple[str, str]]:
    if not ids:
        return {}
    return {
        rid: (start, end)
        for rid, start, end in session.execute(
            text(
                "SELECT id::text, from_entity_id::text, to_entity_id::text "
                "FROM entity_relationships "
                "WHERE project_id = :p AND id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"p": project_id, "ids": sorted(ids)},
        ).all()
    }


def split_routine(
    session: Session,
    project_id: uuid.UUID,
    drifted: list[Moved],
    accepted: dict[str, Any],
    observed: dict[str, Any],
    listed: Listed,
) -> tuple[list[Moved], list[Moved]]:
    """Explained drift items split into (routine, for a person to look at).

    A link opens with the records it joins, so it is routine when one of them
    moved the same way for the same persona and that move was routine. How many
    links came with a record says nothing about how unusual the move was, but a
    first kind of link, or losing the last one, is still for a person.
    ``listed`` is what was accepted this way lately (``still_listed``).
    """
    routine: list[Moved] = []
    links: list[Moved] = []
    unusual: list[Moved] = []
    carried: dict[tuple[str, str], set[str]] = defaultdict(set)
    for item in drifted:
        pid, group = item["persona_id"], item["group"]
        if group.partition(":")[0] == _RELATIONSHIP:
            links.append(item)
        elif _usual_size(
            item,
            accepted[pid][group],
            observed[pid][group],
            _already(listed, pid, group, accepted[pid][group]),
        ) and all(_by_data(item, rid) for rid in (*item["gained"], *item["lost"])):
            routine.append(item)
            for way in ("gained", "lost"):
                carried[pid, way].update(item[way])
        else:
            unusual.append(item)
    ends = _endpoints(
        session,
        project_id,
        {rid for item in links for rid in (*item["gained"], *item["lost"])},
    )
    for item in links:
        pid, group = item["persona_id"], item["group"]
        kept = accepted[pid][group]["count"] > 0 and observed[pid][group]["count"] > 0
        followed = kept and all(
            carried[pid, way].intersection(ends.get(rid, ()))
            for way in ("gained", "lost")
            for rid in item[way]
        )
        (routine if followed else unusual).append(item)
    return routine, unusual


def accept_routine(
    routine: list[Moved],
    baseline: dict[str, Any],
    observed: dict[str, Any],
    now: datetime,
) -> list[dict[str, Any]]:
    """Make routine drift the accepted snapshot; returns how each reads on the Checks screen.

    Says what made the changes, never which records: the screen shows this to
    people who may not open them.
    """
    listed = []
    for item in routine:
        pid, group = item["persona_id"], item["group"]
        looked = {
            key: baseline[pid][group][key]
            for key in ("accepted_by", "accepted_at")
            if key in baseline[pid][group]
        }
        baseline[pid][group] = {**observed[pid][group], **looked, "because": "confirmed_data"}
        causes = [
            explanation["cause"]
            for explanation in (item.get("explanations") or {}).values()
            if explanation.get("moved_by_data") and explanation.get("cause")
        ]
        listed.append(
            {
                "persona_id": pid,
                "persona": item["persona"],
                "group": group,
                "gained": len(item["gained"]),
                "lost": len(item["lost"]),
                "at": now.isoformat(),
                "sources": sorted(
                    {
                        cause["source"]["table_name"]
                        for cause in causes
                        if cause.get("source") and cause["source"].get("table_name")
                    }
                ),
            }
        )
    return listed


def still_listed(
    previous: dict[str, Any] | None, personas: set[str], now: datetime
) -> list[dict[str, Any]]:
    """What earlier checks accepted recently, newest first, for personas that still exist."""
    return [
        item
        for item in (previous or {}).get("routine", [])
        if item["persona_id"] in personas and datetime.fromisoformat(item["at"]) > now - LISTED_FOR
    ]


__all__ = [
    "FEW",
    "MOST_LISTED",
    "accept_routine",
    "seen_before",
    "split_routine",
    "still_listed",
]
