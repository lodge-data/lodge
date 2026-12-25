"""Relationship integrity checks for ontology E2E audits."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import (
    ARCHIVE_REASON_MERGE,
    ARCHIVE_REASON_USER,
    Entity,
    EntityRelationship,
)
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
)
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.relationships import (
    add_relationship_findings,
    relationship_payload,
)


def test_relationship_audit_canonicalizes_archived_revision_members(
    db_session: Session,
    project: Project,
) -> None:
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada Lovelace",
    )
    merged = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="A. Lovelace",
        archived_at=datetime.now(timezone.utc),
        archived_reason=ARCHIVE_REASON_MERGE,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
    )
    db_session.add_all([canonical, merged, target])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=merged.id,
        to_entity_id=target.id,
        relationship_type="works_at",
    )
    definition = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="works_at",
        display_name="Works at",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_many",
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status=GRAPH_REVISION_ACTIVE,
        source_kind="test",
    )
    db_session.add_all([relationship, definition, revision])
    db_session.flush()
    db_session.add(
        OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=project.id,
            contribution_key="doc-a",
            relationship_type="works_at",
            from_entity_id=merged.id,
            to_entity_id=target.id,
            relationship_id=relationship.id,
            evidence_locator={"kind": "document_span", "start": 0},
            status="active",
        )
    )
    db_session.add_all(
        [
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=canonical.id,
                member_entity_id=merged.id,
                membership_status="merged",
            ),
            EntityGraphRevisionMembership(
                tenant_id=project.tenant_id,
                project_id=project.id,
                revision_id=revision.id,
                canonical_entity_id=target.id,
                member_entity_id=target.id,
                membership_status="active",
            ),
        ]
    )
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.commit()
    payload = relationship_payload(db_session, project, limit=10, sample_size=3)
    findings: list[dict[str, object]] = []
    add_relationship_findings(findings, payload)
    assert payload["integrity"]["archived_endpoint_edges"] == 0
    assert payload["integrity"]["raw_archived_endpoint_edges"] == 1
    assert payload["integrity"]["revision_recovered_archived_endpoint_edges"] == 1
    assert payload["integrity"]["revision_recovery_status"] == "fully_recovered"
    assert payload["integrity"]["endpoint_type_mismatch_edges"] == 0
    assert payload["support_distribution"]["supported_edges_with_evidence_locator"] == 1
    assert payload["support_distribution"]["supported_edges_with_source_asset"] == 1
    assert payload["support_distribution"]["supported_edges_missing_source_asset"] == 0
    assert payload["support_distribution"]["supported_edges_with_any_locator"] == 1
    assert payload["support_distribution"]["supported_edges_missing_evidence_locator"] == 0
    assert payload["totals"] == {
        "relationships": 1, "source_asset_bound": 1, "source_located": 1,
        "canonical_row_source_asset_bound": 0,
        "canonical_row_source_located": 0,
        "read_model_source_asset_bound": 1,
        "read_model_source_located": 1,
        "evidence_located": 1,
        "provenance_located": 1,
        "projected": 0,
    }
    assert set(payload["stage_timings_sec"]) >= {
        "integrity",
        "totals",
        "contribution_integrity",
        "support_distribution",
        "contributions_by_projector_and_type",
        "high_support_samples",
    }
    assert all(value >= 0 for value in payload["stage_timings_sec"].values())
    assert payload["high_support_samples"] == [
        {
            "relationship_id": str(relationship.id),
            "relationship_type": "works_at",
            "from_entity_type": "person",
            "from_entity_name": "Ada Lovelace",
            "to_entity_type": "organization",
            "to_entity_name": "Lovelace Lab",
            "contribution_count": 1,
            "projector_id": None,
        }
    ]
    assert findings == []


@pytest.mark.parametrize(
    ("archived_reason", "counted"),
    [(None, 0), (ARCHIVE_REASON_MERGE, 1), (ARCHIVE_REASON_USER, 0)],
    ids=["unattributed", "merge", "removed"],
)
def test_relationship_audit_counts_raw_archived_edges_without_revision(
    db_session: Session,
    project: Project,
    archived_reason: str | None,
    counted: int,
) -> None:
    """Only an endpoint a merge retired is an integrity error."""

    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Archived Person",
        archived_at=datetime.now(timezone.utc),
        archived_reason=archived_reason,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Active Org",
    )
    db_session.add_all([source, target])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="worked_at",
    )
    definition = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="worked_at",
        display_name="Worked at",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_many",
    )
    db_session.add_all([relationship, definition])
    db_session.commit()

    payload = relationship_payload(db_session, project, limit=10, sample_size=3)

    assert payload["integrity"]["archived_endpoint_edges"] == counted
    assert payload["integrity"]["raw_archived_endpoint_edges"] == counted
    assert payload["integrity"]["revision_recovered_archived_endpoint_edges"] == 0
    assert payload["integrity"]["revision_recovery_status"] == (
        "not_recovered" if counted else "not_needed"
    )


def test_relationship_audit_preserves_multi_support_samples(
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Grace Hopper",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Navy",
    )
    db_session.add_all([source, target])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="served_at",
    )
    definition = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="served_at",
        display_name="Served at",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_many",
    )
    db_session.add_all([relationship, definition])
    db_session.flush()
    for index, key in enumerate(("doc-a", "doc-b")):
        db_session.add(
            OntologyRelationshipContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                source_asset_kind="document",
                source_asset_id=project.id,
                contribution_key=key,
                relationship_type="served_at",
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_id=relationship.id,
                evidence_locator={"kind": "document_span", "start": index}
                if index == 0
                else None,
                source_locator={"kind": "document", "index": index} if index == 0 else None,
                status="active",
            )
        )
    db_session.commit()

    payload = relationship_payload(db_session, project, limit=10, sample_size=3)

    assert payload["support_distribution"]["max_support"] == 2
    assert payload["support_distribution"]["supported_edges"] == 1
    assert payload["support_distribution"]["supported_edges_with_source_asset"] == 1
    assert payload["support_distribution"]["supported_edges_missing_source_asset"] == 0
    assert payload["support_distribution"]["supported_edges_with_any_locator"] == 1
    assert payload["totals"]["evidence_located"] == 1
    assert payload["totals"]["provenance_located"] == 1
    summary = payload["contributions_by_projector_and_type"][0]
    assert summary["relationship_type"] == "served_at"
    assert summary["contributions"] == 2
    assert summary["supported_edges"] == 1
    assert summary["unbound_contributions"] == 0
    assert summary["source_asset_bound"] == 2
    assert summary["evidence_located"] == 1
    assert summary["source_located"] == 1
    assert payload["high_support_samples"][0]["relationship_id"] == str(relationship.id)
    assert payload["high_support_samples"][0]["contribution_count"] == 2


def test_relationship_audit_reports_unsupported_edges_and_skips_them_in_samples(
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Katherine Johnson",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="NASA",
    )
    db_session.add_all([source, target])
    db_session.flush()
    supported = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="worked_at",
    )
    unsupported = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=target.id,
        to_entity_id=source.id,
        relationship_type="employed",
    )
    definitions = [
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="worked_at",
            display_name="Worked at",
            from_entity_type="person",
            to_entity_type="organization",
            cardinality="many_to_many",
        ),
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="employed",
            display_name="Employed",
            from_entity_type="organization",
            to_entity_type="person",
            cardinality="many_to_many",
        ),
    ]
    db_session.add_all([supported, unsupported, *definitions])
    db_session.flush()
    db_session.add(
        OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=project.id,
            contribution_key="doc-a",
            relationship_type="worked_at",
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_id=supported.id,
            evidence_locator={"kind": "document_span", "start": 0},
            status="active",
        )
    )
    db_session.commit()
    payload = relationship_payload(db_session, project, limit=10, sample_size=3)
    findings: list[dict[str, object]] = []
    add_relationship_findings(findings, payload)

    assert payload["support_distribution"]["total_edges"] == 2
    assert payload["support_distribution"]["max_support"] == 1
    assert payload["support_distribution"]["supported_edges"] == 1
    assert payload["support_distribution"]["unsupported_edges"] == 1
    assert payload["support_distribution"]["supported_edges_with_source_asset"] == 1
    assert payload["support_distribution"]["supported_edges_missing_source_asset"] == 0
    assert payload["support_distribution"]["supported_edges_missing_evidence_locator"] == 0
    assert {row["relationship_id"] for row in payload["high_support_samples"]} == {
        str(supported.id)
    }
    assert findings == [
        {
            "severity": "error",
            "code": "unsupported_relationship_edges",
            "message": "Canonical relationships are missing active contribution evidence.",
            "count": 1,
        }
    ]


def test_relationship_audit_treats_cross_project_relationship_id_as_missing(
    db_session: Session,
    project: Project,
) -> None:
    other_project = Project(name="Other Project", owner_id=project.owner_id)
    db_session.add(other_project)
    db_session.flush()
    other_source = Entity(
        tenant_id=project.tenant_id,
        project_id=other_project.id,
        entity_type="person",
        canonical_name="Other Person",
    )
    other_target = Entity(
        tenant_id=project.tenant_id,
        project_id=other_project.id,
        entity_type="organization",
        canonical_name="Other Org",
    )
    db_session.add_all([other_source, other_target])
    db_session.flush()
    other_relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=other_project.id,
        from_entity_id=other_source.id,
        to_entity_id=other_target.id,
        relationship_type="worked_at",
    )
    db_session.add(other_relationship)
    db_session.flush()
    db_session.add(
        OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=project.id,
            contribution_key="cross-project-edge",
            relationship_type="worked_at",
            from_entity_id=other_source.id,
            to_entity_id=other_target.id,
            relationship_id=other_relationship.id,
            status="active",
        )
    )
    db_session.commit()

    payload = relationship_payload(db_session, project, limit=10, sample_size=3)
    findings: list[dict[str, object]] = []
    add_relationship_findings(findings, payload)

    assert payload["contribution_integrity"]["missing_relationship_contributions"] == 1
    assert payload["support_distribution"]["total_edges"] == 0
    assert payload["support_distribution"]["supported_edges"] == 0
    assert payload["support_distribution"]["unsupported_edges"] == 0
    assert payload["contributions_by_projector_and_type"][0]["supported_edges"] == 0
    assert payload["high_support_samples"] == []
    assert any(item["code"] == "missing_relationship_contributions" for item in findings)


def test_relationship_audit_flags_supported_edges_without_evidence_locator(
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Mary Jackson",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="NASA",
    )
    db_session.add_all([source, target])
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="worked_at",
    )
    definition = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="worked_at",
        display_name="Worked at",
        from_entity_type="person",
        to_entity_type="organization",
        cardinality="many_to_many",
    )
    db_session.add_all([relationship, definition])
    db_session.flush()
    db_session.add(
        OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=project.id,
            contribution_key="doc-a",
            relationship_type="worked_at",
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_id=relationship.id,
            status="active",
        )
    )
    db_session.commit()
    payload = relationship_payload(db_session, project, limit=10, sample_size=3)
    findings: list[dict[str, object]] = []
    add_relationship_findings(findings, payload)
    assert payload["support_distribution"]["supported_edges"] == 1
    assert payload["support_distribution"]["supported_edges_with_source_asset"] == 1
    assert payload["support_distribution"]["supported_edges_missing_source_asset"] == 0
    assert payload["support_distribution"]["supported_edges_with_evidence_locator"] == 0
    assert payload["support_distribution"]["supported_edges_missing_evidence_locator"] == 1
    assert any(
        item["code"] == "relationship_edges_missing_evidence_locators"
        and item["count"] == 1
        for item in findings
    )
