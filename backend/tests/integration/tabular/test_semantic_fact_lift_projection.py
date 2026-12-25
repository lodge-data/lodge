"""Integration coverage for source-defined semantic fact-lift projection."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as service
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyProfile,
    TabularOntologyProposal,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
)
from backend.modules.ontology.tabular_mapping import (
    approve_tabular_ontology_proposal,
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)
from backend.tests.support.row_stream_helpers import fake_open_row_stream_by_table


@pytest.mark.usefixtures("acting_admin")
def test_semantic_fact_lift_projects_and_cleans_source_defined_edges(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_ontology(
        db_session,
        project=project,
        entity_types=["author", "coauthorship_edge"],
        relationship_types=[
            ("coauthorship_source_author", "coauthorship_edge", "author"),
            ("coauthorship_target_author", "coauthorship_edge", "author"),
            ("coauthored_with", "author", "author"),
        ],
    )
    author_table = _datatable(
        db_session,
        project,
        name="Authors",
        columns=_columns("author_id", "display_name"),
        pk_columns=["author_id"],
    )
    edge_table = _datatable(
        db_session,
        project,
        name="Coauthorship Edges",
        columns=_columns(
            "source_author_id",
            "target_author_id",
            "source_author_name",
            "target_author_name",
            "work_title",
            "publication_year",
            "weight",
        ),
        pk_columns=["source_author_id", "target_author_id", "work_title"],
    )
    author_mapping = _mapping(
        db_session,
        author_table,
        entity_type="author",
        identity_columns=["author_id"],
        name_column="display_name",
    )
    edge_mapping = _mapping(
        db_session,
        edge_table,
        entity_type="coauthorship_edge",
        identity_columns=["source_author_id", "target_author_id", "work_title"],
        name_column="work_title",
        property_mappings=[
            {"property": "publication_year", "column": "publication_year", "type": "number"},
            {"property": "weight", "column": "weight", "type": "number"},
        ],
        relationship_mappings=[
            {
                "relationship_type": "coauthorship_source_author",
                "source_columns": ["source_author_id"],
                "target_mapping_id": str(author_mapping.id),
                "target_identity_columns": ["author_id"],
                "target_entity_type": "author",
            },
            {
                "relationship_type": "coauthorship_target_author",
                "source_columns": ["target_author_id"],
                "target_mapping_id": str(author_mapping.id),
                "target_identity_columns": ["author_id"],
                "target_entity_type": "author",
            },
        ],
        semantic_fact_lifts=[
            {
                "key": "coauthored_with_author_pair",
                "endpoint_roles": {
                    "source_author": {
                        "relationship_type": "coauthorship_source_author",
                        "entity_type": "author",
                    },
                    "target_author": {
                        "relationship_type": "coauthorship_target_author",
                        "entity_type": "author",
                    },
                },
                "relationships": [
                    {
                        "relationship_type": "coauthored_with",
                        "from_role": "source_author",
                        "to_role": "target_author",
                        "from_entity_type": "author",
                        "to_entity_type": "author",
                    }
                ],
                "fact_property_mappings": [
                    {"property": "publication_year", "source_property": "publication_year"},
                    {"property": "weight", "source_property": "weight"},
                ],
            }
        ],
    )
    rows_by_table = {
        author_table.id: [
            {"author_id": "A1", "display_name": "Ada"},
            {"author_id": "A2", "display_name": "Grace"},
        ],
        edge_table.id: [
            {
                "source_author_id": "A1",
                "target_author_id": "A2",
                "source_author_name": "Ada",
                "target_author_name": "Grace",
                "work_title": "Compiler Notes",
                "publication_year": 1952,
                "weight": 1,
            }
        ],
    }
    _patch_rows(monkeypatch, rows_by_table)

    materialize_tabular_ontology_mapping(
        db_session,
        mapping=author_mapping,
        datatable=author_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    edge_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=edge_mapping,
        datatable=edge_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=edge_mapping,
        datatable=edge_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert edge_run.relationship_count == 3
    assert rerun.relationship_count == 3
    semantic_edges = _relationships(db_session, project, "coauthored_with")
    assert len(semantic_edges) == 1
    assert semantic_edges[0].properties["_semantic_fact_lift"]["lift_key"] == (
        "coauthored_with_author_pair"
    )
    assert semantic_edges[0].projector_id.startswith(SEMANTIC_FACT_LIFT_PROJECTOR_KEY)
    contributions = _relationship_contributions(db_session, semantic_edges[0].id)
    assert len(contributions) == 1
    assert contributions[0].projector_id.startswith(SEMANTIC_FACT_LIFT_PROJECTOR_KEY)
    assert contributions[0].relationship_properties["publication_year"] == 1952
    assert contributions[0].relationship_properties["weight"] == 1
    assert contributions[0].evidence_locator["identity"]["work_title"] == "Compiler Notes"
    projection_run = db_session.scalar(
        select(OntologyProjectionRun).where(
            OntologyProjectionRun.metadata_json.contains(
                {"tabular_materialization_run_id": str(rerun.id)}
            )
        )
    )
    assert projection_run is not None
    details = projection_run.stage_statuses["deterministic_relationship_projection"]["details"]
    assert details["direct_relationships"] == 2
    assert details["semantic_fact_lift_relationships"] == 1

    rows_by_table[edge_table.id] = []
    cleanup_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=edge_mapping,
        datatable=edge_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert cleanup_run.relationship_count == 0
    assert _relationships(db_session, project, "coauthored_with") == []
    assert _semantic_contribution_count(db_session, project) == 0


@pytest.mark.usefixtures("acting_admin")
def test_approval_auto_creates_semantic_fact_lift_output_relationship_type(
    db_session: Session,
    project: Project,
) -> None:
    _seed_ontology(
        db_session,
        project=project,
        entity_types=["author", "coauthorship_edge"],
        relationship_types=[
            ("coauthorship_source_author", "coauthorship_edge", "author"),
            ("coauthorship_target_author", "coauthorship_edge", "author"),
        ],
    )
    table = _datatable(
        db_session,
        project,
        name="Coauthorship Edges",
        columns=_columns("source_author_id", "target_author_id", "work_title"),
        pk_columns=["source_author_id", "target_author_id", "work_title"],
    )
    config = {
        "entity_type": "coauthorship_edge",
        "display_name": "Coauthorship Edge",
        "identity_columns": ["source_author_id", "target_author_id", "work_title"],
        "name_column": "work_title",
        "property_mappings": [],
        "relationship_mappings": [],
        "semantic_fact_lifts": [
            {
                "key": "coauthored_with_author_pair",
                "endpoint_roles": {
                    "source_author": {
                        "relationship_type": "coauthorship_source_author",
                        "entity_type": "author",
                    },
                    "target_author": {
                        "relationship_type": "coauthorship_target_author",
                        "entity_type": "author",
                    },
                },
                "relationships": [
                    {
                        "relationship_type": "coauthored_with",
                        "from_role": "source_author",
                        "to_role": "target_author",
                        "from_entity_type": "author",
                        "to_entity_type": "author",
                    }
                ],
                "fact_property_mappings": [],
            }
        ],
        "schema_fingerprint": schema_fingerprint(table),
    }
    proposal = _proposal(db_session, table, config)

    approve_tabular_ontology_proposal(
        db_session,
        proposal=proposal,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    created = db_session.scalar(
        select(RelationshipTypeDefinition).where(
            col(RelationshipTypeDefinition.project_id) == project.id,
            col(RelationshipTypeDefinition.name) == "coauthored_with",
        )
    )
    assert created is not None
    assert created.from_entity_type == "author"
    assert created.to_entity_type == "author"


def _columns(*names: str) -> list[dict[str, str]]:
    return [{"name": name, "type": "TEXT"} for name in names]


def _datatable(
    session: Session,
    project: Project,
    *,
    name: str,
    columns: list[dict[str, str]],
    pk_columns: list[str],
) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=columns,
        row_count=1,
        source_filename=f"{name}.csv",
        pk_columns=pk_columns,
    )
    session.add(table)
    session.commit()
    return table


def _mapping(
    session: Session,
    table: DataTable,
    *,
    entity_type: str,
    identity_columns: list[str],
    name_column: str,
    property_mappings: list[dict[str, str]] | None = None,
    relationship_mappings: list[dict[str, Any]] | None = None,
    semantic_fact_lifts: list[dict[str, Any]] | None = None,
) -> TabularOntologyMapping:
    config = {
        "entity_type": entity_type,
        "display_name": entity_type.replace("_", " ").title(),
        "identity_columns": identity_columns,
        "name_column": name_column,
        "property_mappings": property_mappings or [],
        "relationship_mappings": relationship_mappings or [],
        "semantic_fact_lifts": semantic_fact_lifts or [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{table.display_name} mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    return mapping


def _proposal(
    session: Session,
    table: DataTable,
    mapping_config: dict[str, Any],
) -> TabularOntologyProposal:
    profile = TabularOntologyProfile(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        schema_fingerprint=schema_fingerprint(table),
        profile_fingerprint="semantic-fact-lift-test",
        row_count=1,
        column_profiles=[],
        candidate_keys=[],
        candidate_relationships=[],
        glossary_matches=[],
        warnings=[],
    )
    session.add(profile)
    session.flush()
    proposal = TabularOntologyProposal(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        profile_id=profile.id,
        status="draft",
        title=f"{table.display_name} proposal",
        proposal={},
        mapping_config=mapping_config,
        confidence=0.9,
    )
    session.add(proposal)
    session.commit()
    return proposal


def _seed_ontology(
    session: Session,
    *,
    project: Project,
    entity_types: list[str],
    relationship_types: list[tuple[str, str, str]],
) -> None:
    for entity_type in entity_types:
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=entity_type,
                display_name=entity_type.replace("_", " ").title(),
                properties=[],
            )
        )
    for name, from_type, to_type in relationship_types:
        session.add(
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.replace("_", " ").title(),
                from_entity_type=from_type,
                to_entity_type=to_type,
                cardinality="many_to_many",
                properties=[],
            )
        )
    session.commit()


def _patch_rows(
    monkeypatch: pytest.MonkeyPatch,
    rows_by_table: dict[uuid.UUID, list[dict[str, Any]]],
) -> None:

    monkeypatch.setattr(
        service,
        "open_row_stream",
        fake_open_row_stream_by_table(rows_by_table),
    )


def _relationships(
    session: Session,
    project: Project,
    relationship_type: str,
) -> list[EntityRelationship]:
    return list(
        session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.project_id) == project.id,
                col(EntityRelationship.relationship_type) == relationship_type,
            )
        ).all()
    )


def _relationship_contributions(
    session: Session,
    relationship_id: uuid.UUID,
) -> list[OntologyRelationshipContribution]:
    return list(
        session.scalars(
            select(OntologyRelationshipContribution).where(
                col(OntologyRelationshipContribution.relationship_id) == relationship_id
            )
        ).all()
    )


def _semantic_contribution_count(session: Session, project: Project) -> int:
    return len(
        session.scalars(
            select(OntologyRelationshipContribution.id).where(
                col(OntologyRelationshipContribution.project_id) == project.id,
                col(OntologyRelationshipContribution.projector_id).like(
                    f"{SEMANTIC_FACT_LIFT_PROJECTOR_KEY}%"
                ),
            )
        ).all()
    )
