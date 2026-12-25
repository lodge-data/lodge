"""A problem counts only once a later check, minutes on, still finds it.

Access is applied in steps: records are rewritten, their requirements
recomputed, and each person's visible rows refreshed. A check that lands
between two steps can see a persona briefly lose or gain records that it
has again, or never had, once the steps finish. Reporting that as a failure
alerts people to something that is not there.

So a problem a check finds for the first time is held as *confirming*, with
when it was first seen. It fails the check only when a check at least
``CONFIRM_AFTER`` later still finds it; until then it is shown as being
confirmed and alerts nobody. A problem the previous check already reported
stays reported. A confirming problem the next check no longer finds is
dropped: it was a moment between two steps.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from backend.modules.permissions.view_as.check_alerts import problems

CONFIRM_AFTER = timedelta(minutes=5)
KINDS = ("violations", "drift")
Problem = tuple[str, str, str]
Found = dict[str, list[dict[str, Any]]]


def _empty() -> Found:
    return {kind: [] for kind in KINDS}


def _items(found: Found) -> Iterator[tuple[str, dict[str, Any]]]:
    for kind in KINDS:
        for item in found.get(kind, []):
            yield kind, item


def _keys(kind: str, item: dict[str, Any]) -> set[Problem]:
    return problems({kind: [item]})


@dataclass
class Confirmed:
    failing: Found = field(default_factory=_empty)
    confirming: Found = field(default_factory=_empty)

    def due_at(self) -> datetime | None:
        """When the earliest problem held as confirming is due to be checked again."""
        return min(
            (
                datetime.fromisoformat(item["first_seen"]) + CONFIRM_AFTER
                for _, item in _items(self.confirming)
            ),
            default=None,
        )


def confirm(found: Found, previous: dict[str, Any] | None, now: datetime) -> Confirmed:
    """Split what this check found into confirmed problems and ones still being confirmed."""
    previous = previous or {}
    reported = problems(previous)
    seen = {
        key: datetime.fromisoformat(str(item["first_seen"]))
        for kind, item in _items(previous.get("confirming") or {})
        for key in _keys(kind, item)
    }
    out = Confirmed()
    for kind, item in _items(found):
        keys = _keys(kind, item)
        first = min((seen[key] for key in keys if key in seen), default=now)
        if keys & reported or now - first >= CONFIRM_AFTER:
            out.failing[kind].append(item)
        else:
            out.confirming[kind].append({**item, "first_seen": first.isoformat()})
    return out


__all__ = ["CONFIRM_AFTER", "KINDS", "Confirmed", "confirm"]
