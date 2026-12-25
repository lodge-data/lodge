"""Entity graph revision lookup, listing, and export."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.active_revision_access import (
    active_entity_graph_revision_id as _active_entity_graph_revision_id,
)
from backend.modules.ontology.identity_resolution.revisions.revision_helpers import (
    _revision_snapshot,
)
from backend.modules.ontology.identity_resolution.types import (
    IdentityResolutionError,
)
from backend.modules.permissions.data_access.record_admission import (
    hidden_ids,
    withheld_fields,
)
from backend.modules.permissions.data_access.rules import AccessOperation

#: Memberships admitted per batch: one visibility and one operation probe each.
_EXPORT_BATCH = 5_000


def active_entity_graph_revision_id(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> uuid.UUID | None:
    return _active_entity_graph_revision_id(session, project_id=project_id)


def list_entity_graph_revisions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    limit: int = 100,
) -> list[EntityGraphRevision]:
    stmt = (
        select(EntityGraphRevision)
        .where(col(EntityGraphRevision.project_id) == project_id)
        .order_by(col(EntityGraphRevision.revision_number).desc())
        .limit(limit)
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityGraphRevision.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityGraphRevision.tenant_id) == tenant_id)
    return list(session.exec(stmt))


def export_entity_graph_revision(
    session: Session,
    *,
    revision_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    include_memberships: bool = True,
    limit: int | None = None,
    operation: AccessOperation = "export",
) -> dict[str, Any]:
    """Export a revision with the memberships the caller may disclose for ``operation``.

    Membership snapshots copy entity values, and the membership table is not
    itself policed, so each row is admitted against its entities' current
    access on the caller's governed session: a membership whose member or
    canonical entity is unreadable (or refused for ``operation``) is left out
    and not counted, refused fields are removed from its snapshot, and the
    snapshot of a record holding a protected value the caller is not cleared
    for carries no properties at all, since a saved copy may predate that
    protection.
    """
    revision = session.get(EntityGraphRevision, revision_id)
    if revision is None or revision.tenant_id != tenant_id:
        raise IdentityResolutionError("entity graph revision not found")
    payload: dict[str, Any] = {
        "revision": _revision_snapshot(revision),
        "manifest": dict(revision.metadata_json or {}),
        "membership_mode": (revision.metadata_json or {}).get(
            "membership_mode",
            "full_snapshot",
        ),
    }
    stmt = (
        select(EntityGraphRevisionMembership)
        .where(col(EntityGraphRevisionMembership.revision_id) == revision.id)
        .order_by(
            col(EntityGraphRevisionMembership.canonical_entity_id).asc(),
            col(EntityGraphRevisionMembership.member_entity_id).asc(),
        )
    )
    if not include_memberships:
        # The count alone must not reveal how many hidden records the revision holds.
        payload["membership_count"] = sum(
            len(batch) for batch in _admitted_batches(session, revision, stmt, operation)
        )
        return payload
    if limit is not None:
        stmt = stmt.limit(limit)
    memberships = [
        row for batch in _admitted_batches(session, revision, stmt, operation) for row in batch
    ]
    payload["membership_count"] = (
        len(memberships)
        if limit is None
        else sum(
            len(batch)
            for batch in _admitted_batches(session, revision, stmt.limit(None), operation)
        )
    )
    payload["memberships"] = memberships
    return payload


def _admitted_batches(
    session: Session,
    revision: EntityGraphRevision,
    stmt: Any,
    operation: AccessOperation,
) -> Any:
    """Yield admitted membership dicts, one batched admission per chunk."""

    rows = session.exec(stmt).all()
    for start in range(0, len(rows), _EXPORT_BATCH):
        chunk = rows[start : start + _EXPORT_BATCH]
        ids = {row.member_entity_id for row in chunk} | {
            row.canonical_entity_id for row in chunk if row.canonical_entity_id is not None
        }
        hidden = hidden_ids(session, revision.project_id, AssetKind.ENTITY, ids, operation)
        refused = withheld_fields(session, revision.project_id, AssetKind.ENTITY, ids, operation)
        protected = set(
            session.execute(
                text(
                    "SELECT hidden_id FROM lodge_property_hidden_entities() AS hidden_id "
                    "WHERE hidden_id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": list(ids)},
            ).scalars()
        )
        yield [
            _membership_export(row, refused.get(row.member_entity_id, frozenset()), protected)
            for row in chunk
            if row.member_entity_id not in hidden and row.canonical_entity_id not in hidden
        ]


def _membership_export(
    row: EntityGraphRevisionMembership, refused: frozenset[str], protected: set[uuid.UUID]
) -> dict[str, Any]:
    snapshot = dict(row.entity_snapshot or {})
    if "properties" in snapshot:
        properties = dict(snapshot.get("properties") or {})
        snapshot["properties"] = (
            {}
            if row.member_entity_id in protected
            else {name: value for name, value in properties.items() if name not in refused}
        )
    return {
        "canonical_entity_id": str(row.canonical_entity_id) if row.canonical_entity_id else None,
        "member_entity_id": str(row.member_entity_id),
        "membership_status": row.membership_status,
        "source_decision_id": str(row.source_decision_id) if row.source_decision_id else None,
        "entity_snapshot": snapshot,
    }
