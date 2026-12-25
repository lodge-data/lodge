"""Sparse entity graph revision membership operations."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


def _previous_revision_has_no_effective_memberships(
    session: Session,
    *,
    previous_revision_id: uuid.UUID | None,
) -> bool:
    if previous_revision_id is None:
        return True
    previous = session.get(EntityGraphRevision, previous_revision_id)
    if previous is None or previous.parent_revision_id is not None:
        return False
    return _table_revision_membership_count(session, previous_revision_id) == 0


def _revision_membership_count(session: Session, revision_id: uuid.UUID) -> int:
    revision = session.get(EntityGraphRevision, revision_id)
    if revision is not None:
        stored_count = (revision.metadata_json or {}).get("membership_count")
        if stored_count is not None:
            return int(stored_count)
        if (revision.metadata_json or {}).get("membership_mode") == "canonical_overrides":
            return current_effective_revision_membership_count(session, revision=revision)
    value = session.exec(
        select(func.count(col(EntityGraphRevisionMembership.id))).where(
            col(EntityGraphRevisionMembership.revision_id) == revision_id
        )
    ).one()
    return int(value or 0)


def _table_revision_membership_count(session: Session, revision_id: uuid.UUID) -> int:
    value = session.exec(
        select(func.count(col(EntityGraphRevisionMembership.id))).where(
            col(EntityGraphRevisionMembership.revision_id) == revision_id
        )
    ).one()
    return int(value or 0)


def current_effective_revision_membership_count(
    session: Session,
    *,
    revision: EntityGraphRevision,
) -> int:
    row = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {
                effective_revision_membership_cte(
                    revision_param="revision_id",
                    include_self_overrides=True,
                )
            },
            effective_members AS (
                SELECT entity_row.id AS member_entity_id
                FROM entities entity_row
                WHERE entity_row.project_id = :project_id
                  AND entity_row.archived_at IS NULL
                  AND ((:tenant_id IS NULL AND entity_row.tenant_id IS NULL)
                       OR entity_row.tenant_id = :tenant_id)
                UNION
                -- Canonicals are live once the read model is applied; counting
                -- them here keeps the answer the same before that rewrite runs.
                SELECT unnest(
                    ARRAY[membership.member_entity_id, membership.canonical_entity_id]
                )
                FROM effective_revision_memberships membership
            )
            SELECT count(*)::bigint AS membership_count
            FROM effective_members
            """
        ),
        {
            "revision_id": revision.id,
            "project_id": revision.project_id,
            "tenant_id": revision.tenant_id,
        },
    ).one()
    return int(row.membership_count or 0)


def _entity_graph_revision_signature(
    session: Session,
    *,
    revision: EntityGraphRevision,
    parent: EntityGraphRevision | None,
) -> str:
    parent_signature = parent.graph_signature if parent is not None else None
    if parent_signature:
        overrides_signature = _canonical_override_signature(session, revision_id=revision.id)
        active_state = _active_entity_state_for_signature(
            session,
            revision=revision,
        )
        payload = "|".join(
            (
                "entity_graph_revision:v2",
                parent_signature,
                overrides_signature,
                str(_table_revision_membership_count(session, revision.id)),
                str(active_state["active_entity_count"]),
                str(active_state["active_entity_max_updated_at"] or ""),
            )
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return _full_effective_revision_signature(session, revision=revision)


def _canonical_override_signature(session: Session, *, revision_id: uuid.UUID) -> str:
    row = session.execute(
        text(
            """
            SELECT md5(
                COALESCE(
                    string_agg(
                        md5(
                            COALESCE(canonical_entity_id::text, '')
                            || '|'
                            || member_entity_id::text
                            || '|'
                            || membership_status
                            || '|'
                            || COALESCE(source_decision_id::text, '')
                        ),
                        ''
                        ORDER BY canonical_entity_id ASC NULLS FIRST, member_entity_id ASC
                    ),
                    ''
                )
            ) AS graph_signature
            FROM entity_graph_revision_memberships
            WHERE revision_id = :revision_id
              AND membership_status = 'merged'
              AND canonical_entity_id IS NOT NULL
            """
        ),
        {"revision_id": revision_id},
    ).one()
    return str(row.graph_signature)


def _active_entity_state_for_signature(
    session: Session,
    *,
    revision: EntityGraphRevision,
) -> dict[str, Any]:
    row = session.execute(
        text(
            """
            SELECT
                count(*)::bigint AS active_entity_count,
                max(updated_at) AS active_entity_max_updated_at
            FROM entities
            WHERE project_id = :project_id
              AND archived_at IS NULL
              AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
            """
        ),
        {"project_id": revision.project_id, "tenant_id": revision.tenant_id},
    ).one()
    return {
        "active_entity_count": int(row.active_entity_count or 0),
        "active_entity_max_updated_at": row.active_entity_max_updated_at,
    }


def _full_effective_revision_signature(
    session: Session,
    *,
    revision: EntityGraphRevision,
) -> str:
    row = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {
                effective_revision_membership_cte(
                    revision_param="revision_id",
                    include_self_overrides=True,
                )
            },
            merged_memberships AS (
                SELECT
                    canonical_entity_id,
                    member_entity_id,
                    membership_status,
                    source_decision_id
                FROM effective_revision_memberships
            ),
            active_memberships AS (
                SELECT
                    entity_row.id AS canonical_entity_id,
                    entity_row.id AS member_entity_id,
                    'active'::text AS membership_status,
                    NULL::uuid AS source_decision_id
                FROM entities entity_row
                WHERE entity_row.project_id = :project_id
                  AND entity_row.archived_at IS NULL
                  AND ((:tenant_id IS NULL AND entity_row.tenant_id IS NULL)
                       OR entity_row.tenant_id = :tenant_id)
                  AND NOT EXISTS (
                    SELECT 1
                    FROM merged_memberships merged
                    WHERE merged.member_entity_id = entity_row.id
                  )
            ),
            effective_memberships AS (
                SELECT * FROM active_memberships
                UNION ALL
                SELECT * FROM merged_memberships
            )
            SELECT md5(
                COALESCE(
                    string_agg(
                        md5(
                            COALESCE(canonical_entity_id::text, '')
                            || '|'
                            || member_entity_id::text
                            || '|'
                            || membership_status
                            || '|'
                            || COALESCE(source_decision_id::text, '')
                        ),
                        ''
                        ORDER BY canonical_entity_id ASC NULLS FIRST, member_entity_id ASC
                    ),
                    ''
                )
            ) AS graph_signature
            FROM effective_memberships
            """
        ),
        {
            "revision_id": revision.id,
            "project_id": revision.project_id,
            "tenant_id": revision.tenant_id,
        },
    ).one()
    return str(row.graph_signature)
