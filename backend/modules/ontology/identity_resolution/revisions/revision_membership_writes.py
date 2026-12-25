"""Write helpers for entity graph revision memberships."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_values
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.identity_resolution import EntityGraphRevisionMembership
from backend.modules.ontology.identity_resolution.revisions.revision_components import _chunks
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
)

_MEMBERSHIP_WRITE_CHUNK_SIZE = 5_000
_MEMBERSHIP_COPY_CHUNK_SIZE = 20_000


def bulk_upsert_memberships(session: Session, *, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    # Delta rows changed, so any persisted effective set for these revisions
    # is no longer the walk's answer. No-op for drafts (the common case).
    invalidate_effective_memberships(
        session, revision_ids=list({row["revision_id"] for row in rows})
    )
    branch_id = current_project_branch_id()
    if session.get_bind().dialect.name == "postgresql" and _membership_rows_are_unique(rows):
        table = getattr(EntityGraphRevisionMembership, "__table__")
        # A repair replay writes hundreds of thousands of rows. COPY them a
        # chunk at a time so the copied rows and the COPY buffer stay bounded.
        for chunk in _chunks(rows, _MEMBERSHIP_COPY_CHUNK_SIZE):
            copy_insert_values(
                session,
                table=table,
                values=[{"id": uuid.uuid4(), **_branch_scoped(row, branch_id)} for row in chunk],
            )
        return
    scoped_rows = [_branch_scoped(row, branch_id) for row in rows]
    for chunk in _chunks(scoped_rows, _MEMBERSHIP_WRITE_CHUNK_SIZE):
        session.execute(
            text(
                """
                INSERT INTO entity_graph_revision_memberships (
                    id,
                    tenant_id,
                    created_at,
                    updated_at,
                    project_id,
                    project_branch_id,
                    revision_id,
                    canonical_entity_id,
                    member_entity_id,
                    membership_status,
                    source_decision_id,
                    entity_snapshot
                )
                VALUES (
                    gen_random_uuid(),
                    :tenant_id,
                    :created_at,
                    :updated_at,
                    :project_id,
                    :project_branch_id,
                    :revision_id,
                    :canonical_entity_id,
                    :member_entity_id,
                    :membership_status,
                    :source_decision_id,
                    :entity_snapshot
                )
                ON CONFLICT ON CONSTRAINT uq_entity_graph_revision_membership_member
                DO UPDATE SET
                    canonical_entity_id = EXCLUDED.canonical_entity_id,
                    membership_status = EXCLUDED.membership_status,
                    source_decision_id = EXCLUDED.source_decision_id,
                    entity_snapshot = EXCLUDED.entity_snapshot,
                    updated_at = EXCLUDED.updated_at
                """
            ).bindparams(bindparam("entity_snapshot", type_=JSONB)),
            chunk,
        )


def _branch_scoped(row: dict[str, Any], branch_id: uuid.UUID | None) -> dict[str, Any]:
    return {**row, "project_branch_id": row.get("project_branch_id", branch_id)}


def _membership_rows_are_unique(rows: list[dict[str, Any]]) -> bool:
    seen: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for row in rows:
        key = (row["revision_id"], row["member_entity_id"])
        if key in seen:
            return False
        seen.add(key)
    return True
