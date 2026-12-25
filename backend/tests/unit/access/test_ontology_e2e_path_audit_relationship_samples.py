"""Relationship audit sample regressions."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.relationships.support import (
    _contribution_integrity_sql,
    _sample_sql,
    relationship_high_support_samples,
)


def test_relationship_samples_filter_invalid_relationship_ids_before_limit(
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Valid Source",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Valid Target",
    )
    other_project = Project(name="Other project", owner_id=project.owner_id)
    db_session.add_all([source, target, other_project])
    db_session.flush()
    other_source = Entity(
        tenant_id=project.tenant_id,
        project_id=other_project.id,
        entity_type="person",
        canonical_name="Other Source",
    )
    other_target = Entity(
        tenant_id=project.tenant_id,
        project_id=other_project.id,
        entity_type="organization",
        canonical_name="Other Target",
    )
    db_session.add_all([other_source, other_target])
    db_session.flush()
    valid_relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="valid_edge",
    )
    invalid_relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=other_project.id,
        from_entity_id=other_source.id,
        to_entity_id=other_target.id,
        relationship_type="invalid_edge",
    )
    db_session.add_all([valid_relationship, invalid_relationship])
    db_session.flush()
    db_session.add(
        OntologyRelationshipContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=project.id,
            contribution_key="valid",
            relationship_type="valid_edge",
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_id=valid_relationship.id,
            status="active",
        )
    )
    for index in range(3):
        db_session.add(
            OntologyRelationshipContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                source_asset_kind="document",
                source_asset_id=project.id,
                contribution_key=f"invalid-{index}",
                relationship_type="invalid_edge",
                from_entity_id=other_source.id,
                to_entity_id=other_target.id,
                relationship_id=invalid_relationship.id,
                status="active",
            )
        )
    db_session.commit()

    samples = relationship_high_support_samples(
        db_session,
        project,
        sample_size=1,
        support_distribution={"max_support": 3},
        use_staged_memberships=False,
        active_revision_id=None,
    )

    assert samples == [
        {
            "relationship_id": str(valid_relationship.id),
            "relationship_type": "valid_edge",
            "from_entity_type": "person",
            "from_entity_name": "Valid Source",
            "to_entity_type": "organization",
            "to_entity_name": "Valid Target",
            "contribution_count": 1,
            "projector_id": None,
        }
    ]


def test_relationship_samples_use_staged_revision_memberships_without_recursive_cte() -> None:
    sql = _sample_sql(
        high_support=True,
        use_staged_memberships=True,
        active_revision_id="00000000-0000-0000-0000-000000000000",
    )

    assert "tmp_relationship_audit_endpoint_memberships" in sql
    assert "effective_revision_memberships" not in sql
    assert "WITH RECURSIVE" not in sql


def test_relationship_contribution_integrity_uses_partial_index_probes(
    project: Project,
) -> None:
    sql = _contribution_integrity_sql(project)

    assert "active_contributions AS MATERIALIZED" not in sql
    assert "valid_relationships AS MATERIALIZED" not in sql
    assert sql.count("FROM ontology_relationship_evidence") == 2
    assert "c.relationship_id IS NULL" in sql
    assert "c.relationship_id IS NOT NULL" in sql
    assert "NOT EXISTS" in sql
    assert "WHERE r.id = c.relationship_id" in sql
