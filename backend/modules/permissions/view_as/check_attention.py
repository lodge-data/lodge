"""How many persona-check changes wait for someone to approve them.

The Checks screen lists unexplained drift as changes: personas whose access
moved the same way, on the same records, read as one change. Setup, the
project sidebar and the admin navigation show that same number, so it is
counted here exactly the way the screen groups it (``driftGroups.ts``).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from typing import Any

from sqlmodel import Session, col, select

from backend.models.access.view_as import AccessCheckState

#: What a person needs to review and accept these changes: ``access.check`` to
#: read the check and ``access.rules.write`` to accept, as the routes require.
REVIEW_CAPABILITIES = ("access.check", "access.rules.write")


def unapproved_changes(drift: Iterable[Mapping[str, Any]] | None) -> int:
    """How many changes nobody approved a ``drift`` list holds, grouped as the screen does."""
    keys = {
        (
            item.get("group"),
            tuple(sorted(item.get("gained") or [])),
            tuple(sorted(item.get("lost") or [])),
        )
        for item in drift or []
    }
    return len(keys)


def unapproved_by_project(
    session: Session, project_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Changes nobody approved, per project that has any. One query for every project."""
    wanted = list(dict.fromkeys(project_ids))
    if not wanted:
        return {}
    # Only the drift list leaves the database: a result also holds every
    # persona's records, which this count never reads.
    drift = col(AccessCheckState.result)["drift"]
    rows = session.execute(
        select(AccessCheckState.project_id, drift).where(
            col(AccessCheckState.project_id).in_(wanted),
            col(AccessCheckState.status) == "failing",
        )
    ).all()
    counts = {project_id: unapproved_changes(items) for project_id, items in rows}
    return {project_id: count for project_id, count in counts.items() if count > 0}


__all__ = ["REVIEW_CAPABILITIES", "unapproved_by_project", "unapproved_changes"]
