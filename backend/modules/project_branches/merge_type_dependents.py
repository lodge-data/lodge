"""A merge that deprecates or deletes an entity type that other projects use.

Deprecating or deleting a type directly lists the relationship types and
mappings of other projects that use it and goes ahead only once the caller
acknowledges them. A branch carries the same change to Main at merge time, when
the dependents may differ from the day the branch made it, so the merge asks
again: it is refused with the dependents list unless the merge request
acknowledged them.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.ontology.foreign_inbound import require_dependents_acknowledged
from backend.modules.project_branches.merge_entries import (
    ACKNOWLEDGE_TYPE_DEPENDENTS,
    MergeCommitEntry,
)

_IDS = ARRAY(PG_UUID(as_uuid=True))

# Main's name for each type the merge deletes, and the name of each branch row
# the merge makes deprecated where Main's row (when there is one) is not. A
# change names the branch row and, as its logical id, Main's row.
_ENDED_TYPES_SQL = f"""
    SELECT main.name FROM entity_type_definitions main
    WHERE main.id = ANY(:deleted) AND {main_owned_sql("main", table="entity_type_definitions")}
    UNION
    SELECT copy.name
    FROM unnest(:kept, :kept_main) AS kept(copy_id, main_id)
    JOIN entity_type_definitions copy ON copy.id = kept.copy_id
    LEFT JOIN entity_type_definitions main
      ON main.id = kept.main_id AND main.id <> copy.id
     AND {main_owned_sql("main", table="entity_type_definitions")}
    WHERE copy.deprecated_at IS NOT NULL AND main.deprecated_at IS NULL
"""


def ended_type_names(session: Session, changes: Iterable[MergeCommitEntry]) -> list[str]:
    """The entity types this merge deprecates or deletes on Main."""

    deleted: list[uuid.UUID] = []
    kept: list[MergeCommitEntry] = []
    for change in changes:
        if change.resource_kind != "entity_type":
            continue
        if change.change_type == "deleted":
            deleted.append(change.logical_resource_id)
        else:
            kept.append(change)
    if not deleted and not kept:
        return []
    statement = text(_ENDED_TYPES_SQL).bindparams(
        bindparam("deleted", type_=_IDS),
        bindparam("kept", type_=_IDS),
        bindparam("kept_main", type_=_IDS),
    )
    params = {
        "deleted": deleted,
        "kept": [change.resource_id for change in kept],
        "kept_main": [change.logical_resource_id for change in kept],
    }
    return sorted(session.execute(statement, params).scalars())


def require_merge_type_dependents_acknowledged(
    session: Session,
    *,
    project_id: uuid.UUID,
    changes: Iterable[MergeCommitEntry],
    acknowledged: bool,
) -> None:
    """Refuse the merge while a type it ends has unacknowledged dependents in other projects."""

    for type_name in ended_type_names(session, changes):
        require_dependents_acknowledged(
            session,
            project_id=project_id,
            type_name=type_name,
            acknowledged=acknowledged,
            action="deprecate or delete",
        )


__all__ = [
    "ACKNOWLEDGE_TYPE_DEPENDENTS",
    "ended_type_names",
    "require_merge_type_dependents_acknowledged",
]
