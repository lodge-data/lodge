from __future__ import annotations

from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.resolution import (
    active_revision_row_payload,
    add_resolution_findings,
    revision_payload,
)


def test_revision_payload_validates_compact_membership_count(
    db_session: Session,
    project: Project,
) -> None:
    active = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Active Author",
        aliases=[],
        properties={},
    )
    retired = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Retired Author",
        aliases=[],
        properties={},
        archived_at=datetime.now(timezone.utc),
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="entity_resolution_run",
        metadata_json={
            "membership_mode": "canonical_overrides",
            "membership_count": 2,
        },
    )
    db_session.add_all([active, retired, revision])
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=active.id,
            member_entity_id=retired.id,
            membership_status="merged",
        )
    )
    db_session.commit()

    payload = revision_payload(db_session, revision)

    assert payload is not None
    assert payload["active_read_model_entities"] == 1
    assert payload["effective_merged_members"] == 1
    assert payload["active_merged_member_overlap"] == 0
    assert payload["expected_membership_count"] == 2
    assert payload["membership_count_matches_read_model"] is True
    assert payload["membership_table_rows"] == 1


def test_revision_payload_subtracts_active_merged_member_overlap(
    db_session: Session,
    project: Project,
) -> None:
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Canonical Author",
        aliases=[],
        properties={},
    )
    active_member = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Active Duplicate Author",
        aliases=[],
        properties={},
    )
    archived_member = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Archived Duplicate Author",
        aliases=[],
        properties={},
        archived_at=datetime.now(timezone.utc),
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="entity_resolution_run",
        metadata_json={
            "membership_mode": "canonical_overrides",
            "membership_count": 3,
        },
    )
    db_session.add_all([canonical, active_member, archived_member, revision])
    db_session.flush()
    db_session.add_all(
        [
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=active_member.id,
                membership_status="merged",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=archived_member.id,
                membership_status="merged",
            ),
        ]
    )
    db_session.commit()

    payload = revision_payload(db_session, revision)

    assert payload is not None
    assert payload["active_read_model_entities"] == 2
    assert payload["effective_merged_members"] == 2
    assert payload["active_merged_member_overlap"] == 1
    assert payload["expected_membership_count"] == 3
    assert payload["membership_count_matches_read_model"] is True
    assert payload["membership_table_rows"] == 2


def test_active_revision_row_payload_counts_only_active_revisions(
    db_session: Session,
    project: Project,
) -> None:
    first = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="inactive",
        source_kind="baseline",
        metadata_json={},
    )
    second = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=2,
        status="active",
        source_kind="entity_resolution_run",
        metadata_json={},
    )
    project.active_entity_graph_revision_id = second.id
    db_session.add_all([first, second, project])
    db_session.commit()

    payload = active_revision_row_payload(db_session, project)

    assert payload["active_rows"] == 1
    assert payload["active_revision_ids"] == [str(second.id)]
    assert payload["active_revision_rows_truncated"] is False


def test_resolution_findings_fail_on_multiple_active_revision_rows() -> None:
    findings: list[dict] = []

    add_resolution_findings(
        findings,
        {
            "active_revision_rows": {
                "active_rows": 2,
                "active_revision_ids": ["revision-2", "revision-1"],
                "active_revision_rows_truncated": False,
            },
            "invalid_contracts": {},
            "duplicate_identifier_blocks_top": [],
            "latest_runs_by_type": [],
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "entity_graph_revision_active_row_count_invalid",
            "message": "Project must have exactly one active entity graph revision row.",
            "active_rows": 2,
            "active_revision_ids": ["revision-2", "revision-1"],
            "active_revision_rows_truncated": False,
        }
    ]


def test_resolution_findings_fail_on_revision_membership_count_mismatch() -> None:
    findings: list[dict] = []

    add_resolution_findings(
        findings,
        {
            "active_revision": {
                "id": "revision-1",
                "membership_mode": "canonical_overrides",
                "membership_count": 10,
                "expected_membership_count": 9,
                "active_read_model_entities": 7,
                "effective_merged_members": 2,
                "active_merged_member_overlap": 0,
                "membership_count_matches_read_model": False,
            },
            "invalid_contracts": {},
            "duplicate_identifier_blocks_top": [],
            "latest_runs_by_type": [],
        },
    )

    assert findings == [
        {
            "severity": "error",
            "code": "entity_graph_revision_membership_count_mismatch",
            "message": (
                "Active graph revision membership count does not match the active "
                "read model plus effective merged members."
            ),
            "revision_id": "revision-1",
            "membership_count": 10,
            "expected_membership_count": 9,
            "active_read_model_entities": 7,
            "effective_merged_members": 2,
            "active_merged_member_overlap": 0,
        }
    ]
