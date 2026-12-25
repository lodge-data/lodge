from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_graph_fact_proposals import (
    GRAPH_FACT_KIND_RELATIONSHIP,
)
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.graph_facts.service import (
    accept_graph_fact_proposal,
    upsert_graph_fact_proposal,
)
from backend.modules.ontology.read_models.specialization_facets import (
    specialization_facet_map_for_entity,
)
from backend.modules.ontology.specialization import (
    SPECIALIZATION_RELATIONSHIP_TYPE,
    ensure_specialization_relationship_type,
    require_specialization_endpoints,
    specialization_edge_would_cycle,
)


def test_specialization_type_is_seeded_once(
    db_session: Session,
    project: Project,
) -> None:
    first = ensure_specialization_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    second = ensure_specialization_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )

    assert first.id == second.id
    assert first.name == SPECIALIZATION_RELATIONSHIP_TYPE
    assert first.from_entity_type == "*"
    assert first.to_entity_type == "*"
    assert first.cardinality == "many_to_one"


def test_accepted_specialization_writes_relationship_contribution_and_facet_map(
    db_session: Session,
    project: Project,
) -> None:
    university = _entity(db_session, project, "university", "University of Michigan")
    football = _entity(db_session, project, "sports_team", "Michigan football")
    db_session.add_all(
        [
            _type(project, "university"),
            _type(project, "sports_team"),
        ]
    )
    db_session.commit()
    require_specialization_endpoints(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=football.id,
        to_entity_id=university.id,
    )
    ensure_specialization_relationship_type(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )

    result = upsert_graph_fact_proposal(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        fact_kind=GRAPH_FACT_KIND_RELATIONSHIP,
        title="Michigan football specializes University of Michigan",
        proposed_payload={"properties": {"specialization_kind": "athletics"}},
        rationale="football is a separately addressable athletics facet of the university",
        protected=True,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=football.id,
        source_locator=None,
        evidence_locator={"properties": ["specialization_kind"]},
        evidence_summary="directional university/program evidence",
        projector_id="contract_specialization_test",
        write_scope="contract_specialization_test",
        confidence=0.99,
        from_entity_id=football.id,
        to_entity_id=university.id,
        relationship_type=SPECIALIZATION_RELATIONSHIP_TYPE,
        review_policy={"schema": "test"},
    )
    proposal = accept_graph_fact_proposal(
        db_session,
        result.proposal.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        actor_id=None,
    )
    db_session.commit()

    relationship = db_session.get(EntityRelationship, proposal.relationship_id)
    assert relationship is not None
    assert relationship.from_entity_id == football.id
    assert relationship.to_entity_id == university.id
    assert relationship.relationship_type == SPECIALIZATION_RELATIONSHIP_TYPE
    contribution = db_session.exec(
        select(OntologyRelationshipContribution).where(
            col(OntologyRelationshipContribution.relationship_id) == relationship.id
        )
    ).first()
    assert contribution is not None
    assert contribution.relationship_type == SPECIALIZATION_RELATIONSHIP_TYPE

    facet_map = specialization_facet_map_for_entity(db_session, university)
    assert facet_map["total_facets"] == 1
    assert facet_map["groups"][0]["key"] == "athletics"
    assert facet_map["groups"][0]["facets"][0]["entity_id"] == str(football.id)


def test_specialization_cycles_are_rejected(
    db_session: Session,
    project: Project,
) -> None:
    parent = _entity(db_session, project, "organization", "Parent")
    child = _entity(db_session, project, "organization", "Child")
    db_session.add(
        EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=child.id,
            to_entity_id=parent.id,
            relationship_type=SPECIALIZATION_RELATIONSHIP_TYPE,
            properties={},
            review_status="accepted",
        )
    )
    db_session.commit()

    assert specialization_edge_would_cycle(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=parent.id,
        to_entity_id=child.id,
    )
    try:
        require_specialization_endpoints(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=parent.id,
            to_entity_id=child.id,
        )
    except ValueError as exc:
        assert "cycle" in str(exc)
    else:
        raise AssertionError("expected specialization cycle rejection")


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[4] / "training").exists(),
    reason="training tools are not in the public tree",
)
def test_m3_relationship_importer_uses_only_graph_fact_proposals() -> None:
    source = (
        Path(__file__).resolve().parents[4]
        / "training"
        / "m3"
        / "review"
        / "apply_review_package_relationships.py"
    ).read_text(encoding="utf-8")

    assert "upsert_graph_fact_proposal" in source
    assert "accept_graph_fact_proposal" in source
    assert "EntityRelationship" not in source
    assert "SPECIALIZATION_RELATIONSHIP_TYPE" in source
    assert "team_of" not in source


def test_multi_outcome_ingestion_uses_only_graph_fact_proposals() -> None:
    importer = (
        Path(__file__).resolve().parents[4]
        / "backend"
        / "modules"
        / "ontology"
        / "identity_resolution"
        / "specialization_relationship_import.py"
    ).read_text(encoding="utf-8")
    bridge = (
        Path(__file__).resolve().parents[4]
        / "backend"
        / "modules"
        / "ontology"
        / "identity_resolution"
        / "multi_outcome_import"
        / "apply.py"
    ).read_text(encoding="utf-8")

    assert "upsert_graph_fact_proposal" in importer
    assert "accept_graph_fact_proposal" in importer
    assert "EntityRelationship" not in importer
    assert "relationship_type must be" in importer
    assert "SPECIALIZATION_RELATIONSHIP_TYPE" in importer
    assert "import_specialization_relationship_plan_rows" in bridge
    assert "EntityRelationship" not in bridge


def _entity(
    session: Session,
    project: Project,
    entity_type: str,
    canonical_name: str,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=canonical_name,
        aliases=[canonical_name],
        properties={},
        mention_count=1,
        source_documents=[],
        context_summary=canonical_name,
    )
    session.add(entity)
    session.flush()
    return entity


def _type(project: Project, name: str) -> EntityTypeDefinition:
    return EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        stratum="world",
    )
