"""Compaction for legacy full entity graph revision memberships."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    invalidate_effective_memberships,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


@dataclass(frozen=True)
class RevisionMembershipCompactionResult:
    revisions_compacted: int
    membership_rows_removed: int


def compact_legacy_entity_graph_revision_memberships(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> RevisionMembershipCompactionResult:
    """Rewrite legacy full membership snapshots as sparse canonical overrides.

    A missing membership row means the member resolves to itself unless an
    ancestor revision supplies a newer override. Therefore a row is redundant
    when it matches the parent's effective canonical value, or when a root
    revision stores a self-canonical row.
    """

    revisions = session.execute(
        text(
            """
            SELECT id, parent_revision_id
            FROM entity_graph_revisions
            WHERE coalesce(metadata_json->>'membership_mode', '') != 'canonical_overrides'
              AND (:project_filter_enabled IS FALSE OR project_id = :project_id)
              AND (
                :tenant_filter_enabled IS FALSE
                OR ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
              )
            ORDER BY project_id ASC, revision_number ASC, created_at ASC, id ASC
            """
        ),
        {
            "tenant_id": tenant_id,
            "tenant_filter_enabled": tenant_id is not None,
            "project_id": project_id,
            "project_filter_enabled": project_id is not None,
        },
    ).mappings()
    revisions_compacted = 0
    membership_rows_removed = 0
    for revision in revisions:
        removed = _delete_redundant_memberships(
            session,
            revision_id=revision["id"],
            parent_revision_id=revision["parent_revision_id"],
        )
        _mark_revision_compacted(session, revision_id=revision["id"], removed=removed)
        revisions_compacted += 1
        membership_rows_removed += removed
    return RevisionMembershipCompactionResult(
        revisions_compacted=revisions_compacted,
        membership_rows_removed=membership_rows_removed,
    )


def _delete_redundant_memberships(
    session: Session,
    *,
    revision_id: uuid.UUID,
    parent_revision_id: uuid.UUID | None,
) -> int:
    # Compaction deletes only rows the parent chain already implies, so the
    # effective set is unchanged by construction — but the persisted-store
    # invariant is "any delta write invalidates", and keeping it absolute is
    # worth one indexed no-op delete.
    invalidate_effective_memberships(session, revision_ids=[revision_id])
    row = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {
                effective_revision_membership_cte(
                    revision_param="parent_revision_id",
                    membership_name="parent_effective_memberships",
                    include_self_overrides=True,
                )
            },
            deletable AS (
                SELECT current_membership.id
                FROM entity_graph_revision_memberships current_membership
                LEFT JOIN parent_effective_memberships parent_membership
                  ON parent_membership.member_entity_id = current_membership.member_entity_id
                WHERE current_membership.revision_id = :revision_id
                  AND current_membership.membership_status IN ('active', 'merged')
                  AND current_membership.canonical_entity_id IS NOT NULL
                  AND current_membership.canonical_entity_id = COALESCE(
                    parent_membership.canonical_entity_id,
                    current_membership.member_entity_id
                  )
            ),
            deleted AS (
                DELETE FROM entity_graph_revision_memberships membership
                USING deletable
                WHERE membership.id = deletable.id
                RETURNING 1
            )
            SELECT count(*)::bigint AS removed_count
            FROM deleted
            """
        ),
        {"revision_id": revision_id, "parent_revision_id": parent_revision_id},
    ).one()
    return int(row.removed_count or 0)


def _mark_revision_compacted(
    session: Session,
    *,
    revision_id: uuid.UUID,
    removed: int,
) -> None:
    session.execute(
        text(
            """
            UPDATE entity_graph_revisions
            SET metadata_json = (
                (coalesce(metadata_json, '{}'::jsonb) - 'membership_count')
                || jsonb_build_object(
                    'membership_mode', 'canonical_overrides',
                    'legacy_membership_compacted', true,
                    'legacy_membership_rows_removed', :removed
                )
            ),
            updated_at = now()
            WHERE id = :revision_id
            """
        ),
        {"revision_id": revision_id, "removed": removed},
    )


__all__ = [
    "RevisionMembershipCompactionResult",
    "compact_legacy_entity_graph_revision_memberships",
]
