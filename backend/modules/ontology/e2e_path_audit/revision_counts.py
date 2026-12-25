"""Revision count fidelity helpers for ontology path audits."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.e2e_path_audit.shared import scalar, tenant_predicate_sql
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


def revision_count_payload(
    session: Session,
    revision: EntityGraphRevision,
    *,
    membership_table_rows: int,
) -> dict[str, Any]:
    stored_membership_count = int(
        (revision.metadata_json or {}).get("membership_count") or membership_table_rows or 0
    )
    membership_mode = (revision.metadata_json or {}).get("membership_mode")
    active_read_model_entities = _active_read_model_entity_count(session, revision)
    effective_merged_members = _effective_merged_member_count(session, revision)
    if membership_mode == "canonical_overrides":
        active_merged_member_overlap = _active_merged_member_overlap_count(session, revision)
        effective_membership_count = (
            active_read_model_entities
            + effective_merged_members
            - active_merged_member_overlap
        )
    else:
        active_merged_member_overlap = 0
        effective_membership_count = active_read_model_entities + effective_merged_members
    return {
        "membership_count": stored_membership_count,
        "membership_table_rows": membership_table_rows,
        "active_read_model_entities": active_read_model_entities,
        "effective_merged_members": effective_merged_members,
        "active_merged_member_overlap": active_merged_member_overlap,
        "expected_membership_count": effective_membership_count,
        "membership_count_matches_read_model": (
            stored_membership_count == effective_membership_count
        ),
    }


def add_revision_count_findings(
    findings: list[dict[str, Any]],
    revision: dict[str, Any],
) -> None:
    if (
        revision.get("membership_mode") == "canonical_overrides"
        and not revision.get("membership_count_matches_read_model", True)
    ):
        findings.append(
            {
                "severity": "error",
                "code": "entity_graph_revision_membership_count_mismatch",
                "message": (
                    "Active graph revision membership count does not match the active "
                    "read model plus effective merged members."
                ),
                "revision_id": revision.get("id"),
                "membership_count": int(revision.get("membership_count") or 0),
                "expected_membership_count": int(
                    revision.get("expected_membership_count") or 0
                ),
                "active_read_model_entities": int(
                    revision.get("active_read_model_entities") or 0
                ),
                "effective_merged_members": int(
                    revision.get("effective_merged_members") or 0
                ),
                "active_merged_member_overlap": int(
                    revision.get("active_merged_member_overlap") or 0
                ),
            }
        )


def _active_read_model_entity_count(session: Session, revision: EntityGraphRevision) -> int:
    value = scalar(
        session,
        f"""
        SELECT count(*)::bigint
        FROM entities entity_row
        WHERE entity_row.project_id = :project_id
          AND {tenant_predicate_sql("entity_row")}
          AND entity_row.archived_at IS NULL
        """,
        {"project_id": revision.project_id, "tenant_id": revision.tenant_id},
    )
    return int(value or 0)


def _effective_merged_member_count(session: Session, revision: EntityGraphRevision) -> int:
    if (revision.metadata_json or {}).get("membership_mode") != "canonical_overrides":
        value = scalar(
            session,
            """
            SELECT count(*)::bigint
            FROM entity_graph_revision_memberships
            WHERE revision_id = :revision_id
              AND membership_status = 'merged'
              AND canonical_entity_id IS NOT NULL
            """,
            {"revision_id": revision.id},
        )
        return int(value or 0)
    row = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(revision_param="revision_id")}
            SELECT count(*)::bigint AS member_count
            FROM effective_revision_memberships
            """
        ),
        {"revision_id": revision.id},
    ).one()
    return int(row.member_count or 0)


def _active_merged_member_overlap_count(
    session: Session,
    revision: EntityGraphRevision,
) -> int:
    if (revision.metadata_json or {}).get("membership_mode") != "canonical_overrides":
        return 0
    row = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(revision_param="revision_id")}
            SELECT count(DISTINCT entity_row.id)::bigint AS overlap_count
            FROM entities entity_row
            JOIN effective_revision_memberships membership
              ON membership.member_entity_id = entity_row.id
            WHERE entity_row.project_id = :project_id
              AND {tenant_predicate_sql("entity_row")}
              AND entity_row.archived_at IS NULL
            """
        ),
        {
            "revision_id": revision.id,
            "project_id": revision.project_id,
            "tenant_id": revision.tenant_id,
        },
    ).one()
    return int(row.overlap_count or 0)
