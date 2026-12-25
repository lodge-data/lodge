"""Semantic support-density coverage for the ontology path audit."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.e2e_path_audit import collect_ontology_e2e_path_audit
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
)


def test_e2e_path_audit_distinguishes_semantic_support_from_unbound_lifts(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    table = _table(db_session, project)
    mapping = _mapping(db_session, project=project, table=table)
    author = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    publication = _entity(db_session, project, entity_type="publication", name="Compiler Notes")
    edge = _relationship(
        db_session,
        project,
        from_entity=author,
        to_entity=publication,
        relationship_type="authored",
    )
    _semantic_lift_contribution(db_session, project, table, mapping, edge, index=1)
    _semantic_lift_contribution(db_session, project, table, mapping, edge, index=2)
    _semantic_lift_contribution(db_session, project, table, mapping, None, index=3)
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    semantic_rows = payload["semantic_relationship_projection"]["semantic_fact_lift_contributions"]
    authored = next(row for row in semantic_rows if row["relationship_type"] == "authored")
    assert authored["contributions"] == 3
    assert authored["edges"] == 1
    assert authored["reinforced_support_contributions"] == 1
    assert authored["duplicate_support_contributions"] == 1
    assert authored["unbound_contributions"] == 1
    assert authored["max_support_contributions_per_edge"] == 2
    summary = payload["semantic_relationship_projection"]["semantic_fact_lift_summary"]
    assert summary["configured_active_mappings"] == 1
    assert summary["configured_lifts"] == 1
    assert summary["relationship_types"] == 1
    assert summary["contributions"] == 3
    assert summary["edges"] == 1
    assert summary["reinforced_support_contributions"] == 1
    assert summary["duplicate_support_contributions"] == 1
    assert summary["unbound_contributions"] == 1
    assert summary["evidence_located"] == 3
    assert summary["evidence_summarized"] == 3
    assert summary["evidence_coverage_ratio"] == 1.0
    assert summary["evidence_summary_coverage_ratio"] == 1.0
    assert summary["edge_materialization_ratio"] == 0.666667
    assert summary["distinct_edge_materialization_ratio"] == 0.333333
    support_quality = payload["semantic_relationship_projection"][
        "semantic_fact_lift_support_quality"
    ]
    assert support_quality["reinforced_edges"] == 1
    assert support_quality["reinforced_support_contributions"] == 1
    assert support_quality["duplicate_support_contributions"] == 1
    assert support_quality["distinct_evidence_reinforced_edges"] == 1
    assert support_quality["distinct_evidence_reinforced_support_contributions"] == 1
    assert support_quality["repeated_evidence_edges"] == 0
    assert support_quality["repeated_evidence_support_contributions"] == 0
    assert support_quality["repeated_evidence_samples"] == []
    assert set(payload["semantic_relationship_projection"]["stage_timings_sec"]) >= {
        "non_llm_relationship_contributions",
        "semantic_fact_lift_contributions",
        "semantic_fact_lift_support_quality",
        "source_defined_lift_opportunities",
        "configured_semantic_fact_lifts",
        "configured_semantic_fact_lifts_without_outputs",
        "semantic_fact_lift_summary",
    }
    assert all(
        value >= 0
        for value in payload["semantic_relationship_projection"]["stage_timings_sec"].values()
    )
    assert any(
        item["code"] == "semantic_fact_lift_relationships_unbound" for item in payload["findings"]
    )
    assert not any(
        item["code"] == "semantic_fact_lift_repeated_evidence_support"
        for item in payload["findings"]
    )


def test_e2e_path_audit_flags_repeated_semantic_support_evidence(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    table = _table(db_session, project)
    mapping = _mapping(db_session, project=project, table=table)
    author = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    publication = _entity(db_session, project, entity_type="publication", name="Compiler Notes")
    edge = _relationship(
        db_session,
        project,
        from_entity=author,
        to_entity=publication,
        relationship_type="authored",
    )
    _semantic_lift_contribution(
        db_session,
        project,
        table,
        mapping,
        edge,
        index=1,
        evidence_key="same-row",
    )
    _semantic_lift_contribution(
        db_session,
        project,
        table,
        mapping,
        edge,
        index=2,
        evidence_key="same-row",
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    support_quality = payload["semantic_relationship_projection"][
        "semantic_fact_lift_support_quality"
    ]
    assert support_quality["reinforced_edges"] == 1
    assert support_quality["reinforced_support_contributions"] == 1
    assert support_quality["duplicate_support_contributions"] == 1
    assert support_quality["distinct_evidence_reinforced_edges"] == 0
    assert support_quality["distinct_evidence_reinforced_support_contributions"] == 0
    assert support_quality["repeated_evidence_edges"] == 1
    assert support_quality["repeated_evidence_support_contributions"] == 1
    assert support_quality["repeated_evidence_samples"] == [
        {
            "relationship_type": "authored",
            "relationship_id": str(edge.id),
            "support_rows": 2,
            "evidence_located": 2,
            "distinct_evidence_locators": 1,
            "repeated_evidence_support_contributions": 1,
        }
    ]
    finding = next(
        item
        for item in payload["findings"]
        if item["code"] == "semantic_fact_lift_repeated_evidence_support"
    )
    assert finding["severity"] == "error"
    assert finding["repeated_evidence_support_contributions"] == 1


def test_e2e_path_audit_flags_semantic_lift_missing_evidence_locator(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    table = _table(db_session, project)
    mapping = _mapping(db_session, project=project, table=table)
    author = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    publication = _entity(db_session, project, entity_type="publication", name="Compiler Notes")
    edge = _relationship(
        db_session,
        project,
        from_entity=author,
        to_entity=publication,
        relationship_type="authored",
    )
    _semantic_lift_contribution(
        db_session,
        project,
        table,
        mapping,
        edge,
        index=1,
        evidence_locator=False,
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    summary = payload["semantic_relationship_projection"]["semantic_fact_lift_summary"]
    assert summary["contributions"] == 1
    assert summary["evidence_located"] == 0
    assert summary["missing_evidence_locators"] == 1
    finding = next(
        item
        for item in payload["findings"]
        if item["code"] == "semantic_fact_lift_evidence_missing"
    )
    assert finding == {
        "severity": "error",
        "code": "semantic_fact_lift_evidence_missing",
        "message": (
            "Semantic fact-lift relationship contributions are missing granular evidence locators."
        ),
        "missing_evidence_locators": 1,
        "contributions": 1,
        "evidence_located": 0,
    }


def test_e2e_path_audit_flags_semantic_lift_missing_evidence_summary(
    db_session: Session,
    project: Project,
) -> None:
    _active_revision(db_session, project, membership_count=2)
    table = _table(db_session, project)
    mapping = _mapping(db_session, project=project, table=table)
    author = _entity(db_session, project, entity_type="author", name="Ada Lovelace")
    publication = _entity(db_session, project, entity_type="publication", name="Compiler Notes")
    edge = _relationship(
        db_session,
        project,
        from_entity=author,
        to_entity=publication,
        relationship_type="authored",
    )
    _semantic_lift_contribution(
        db_session,
        project,
        table,
        mapping,
        edge,
        index=1,
        evidence_summary=False,
    )
    db_session.commit()

    payload = collect_ontology_e2e_path_audit(
        db_session,
        project_id=project.id,
        read_only=False,
    )

    summary = payload["semantic_relationship_projection"]["semantic_fact_lift_summary"]
    assert summary["contributions"] == 1
    assert summary["evidence_summarized"] == 0
    assert summary["missing_evidence_summaries"] == 1
    finding = next(
        item
        for item in payload["findings"]
        if item["code"] == "semantic_fact_lift_evidence_summary_missing"
    )
    assert finding == {
        "severity": "error",
        "code": "semantic_fact_lift_evidence_summary_missing",
        "message": (
            "Semantic fact-lift relationship contributions are missing "
            "human-readable evidence summaries."
        ),
        "missing_evidence_summaries": 1,
        "contributions": 1,
        "evidence_summarized": 0,
    }


def _active_revision(
    session: Session,
    project: Project,
    *,
    membership_count: int,
) -> EntityGraphRevision:
    revision = EntityGraphRevision(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
        metadata_json={"membership_count": membership_count},
    )
    project.active_entity_graph_revision_id = revision.id
    session.add(project)
    session.add(revision)
    session.flush()
    return revision


def _table(session: Session, project: Project) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Authorships",
        pg_table_name=f"data_{project.id.hex[:8]}_semantic_support",
        columns=[{"name": "author_id"}, {"name": "publication_id"}],
        row_count=3,
    )
    session.add(table)
    session.flush()
    return table


def _mapping(
    session: Session,
    *,
    project: Project,
    table: DataTable,
) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        status="active",
        name="authorship semantic lift mapping",
        schema_fingerprint="fixture-schema",
        mapping_config={
            "entity_type": "authorship",
            "relationship_mappings": [],
            "semantic_fact_lifts": [{"key": "authored_publication"}],
        },
    )
    session.add(mapping)
    session.flush()
    return mapping


def _entity(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    name: str,
) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _relationship(
    session: Session,
    project: Project,
    *,
    from_entity: Entity,
    to_entity: Entity,
    relationship_type: str,
) -> EntityRelationship:
    relationship = EntityRelationship(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type=relationship_type,
    )
    session.add(relationship)
    session.flush()
    return relationship


def _semantic_lift_contribution(
    session: Session,
    project: Project,
    table: DataTable,
    mapping: TabularOntologyMapping,
    relationship: EntityRelationship | None,
    *,
    index: int,
    evidence_key: str | None = None,
    evidence_locator: bool = True,
    evidence_summary: bool = True,
) -> OntologyRelationshipContribution:
    projector_id = f"{SEMANTIC_FACT_LIFT_PROJECTOR_KEY}:{mapping.id}:authored_publication"
    contribution = OntologyRelationshipContribution(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=table.id,
        source_locator={"row_key": f"row-{index}"},
        contribution_key=f"semantic-{index}",
        relationship_type="authored",
        evidence_locator=(
            {"row_key": evidence_key or f"row-{index}"} if evidence_locator else None
        ),
        evidence_summary=f"row {evidence_key or f'row-{index}'}" if evidence_summary else None,
        from_entity_id=relationship.from_entity_id if relationship is not None else None,
        to_entity_id=relationship.to_entity_id if relationship is not None else None,
        relationship_id=relationship.id if relationship is not None else None,
        projector_id=projector_id,
        write_scope=projector_id,
        status="active",
    )
    session.add(contribution)
    session.flush()
    return contribution
