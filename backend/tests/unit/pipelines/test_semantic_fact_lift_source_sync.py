"""Tests for source-defined semantic fact-lift sync."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
    TabularOntologyProfile,
)
from backend.modules.ontology.semantic_fact_lift.source_sync import (
    sync_source_defined_semantic_fact_lifts_for_mapping,
)
from backend.modules.ontology.semantic_fact_lift.store import preload_relationship_cache
from backend.modules.ontology.tabular_mapping import schema_fingerprint


def test_source_defined_semantic_fact_lift_sync_repairs_stale_openalex_mapping(
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity_types(db_session, project, ["author", "publication", "authorship"])
    authors = _datatable(
        db_session,
        project,
        name="OpenAlex Authors",
        source_path="openalex://fixture/authors",
        columns=_columns("author_id", "display_name"),
    )
    works = _datatable(
        db_session,
        project,
        name="OpenAlex Works",
        source_path="openalex://fixture/works",
        columns=_columns("work_id", "title"),
    )
    authorships = _datatable(
        db_session,
        project,
        name="OpenAlex Authorships",
        source_path="openalex://fixture/authorships",
        columns=_columns(
            "work_id",
            "author_id",
            "institution_id",
            "work_title",
            "author_name",
            "publication_year",
        ),
    )
    _profile(db_session, authorships, row_count=1)
    mapping = _mapping_without_lift(
        db_session,
        authorships,
        relationship_mappings=[
            {
                "relationship_type": "authorship_author",
                "source_columns": ["author_id"],
                "target_datatable_id": str(authors.id),
                "target_identity_columns": ["author_id"],
                "target_entity_type": "author",
            },
            {
                "relationship_type": "authorship_publication",
                "source_columns": ["work_id"],
                "target_datatable_id": str(works.id),
                "target_identity_columns": ["work_id"],
                "target_entity_type": "publication",
            },
        ],
    )

    result = sync_source_defined_semantic_fact_lifts_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        materialize=False,
    )
    db_session.commit()
    db_session.refresh(mapping)

    assert result.status == "updated"
    assert result.added_lifts == 1
    assert mapping.mapping_config["semantic_fact_lifts"][0]["key"] == "authored_publication"
    authored = db_session.scalar(
        select(RelationshipTypeDefinition).where(
            col(RelationshipTypeDefinition.project_id) == project.id,
            col(RelationshipTypeDefinition.name) == "authored",
        )
    )
    assert authored is not None
    assert authored.from_entity_type == "author"
    assert authored.to_entity_type == "publication"


def test_source_defined_semantic_fact_lift_sync_can_project_existing_facts(
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity_types(db_session, project, ["author", "publication", "authorship"])
    authors = _datatable(
        db_session,
        project,
        name="OpenAlex Authors",
        source_path="openalex://fixture-existing/authors",
        columns=_columns("author_id", "display_name"),
    )
    works = _datatable(
        db_session,
        project,
        name="OpenAlex Works",
        source_path="openalex://fixture-existing/works",
        columns=_columns("work_id", "title"),
    )
    authorships = _datatable(
        db_session,
        project,
        name="OpenAlex Authorships",
        source_path="openalex://fixture-existing/authorships",
        columns=_columns(
            "work_id",
            "author_id",
            "institution_id",
            "work_title",
            "author_name",
            "publication_year",
        ),
    )
    _profile(db_session, authorships, row_count=1)
    mapping = _mapping_without_lift(
        db_session,
        authorships,
        relationship_mappings=[
            {
                "relationship_type": "authorship_author",
                "source_columns": ["author_id"],
                "target_datatable_id": str(authors.id),
                "target_identity_columns": ["author_id"],
                "target_entity_type": "author",
            },
            {
                "relationship_type": "authorship_publication",
                "source_columns": ["work_id"],
                "target_datatable_id": str(works.id),
                "target_identity_columns": ["work_id"],
                "target_entity_type": "publication",
            },
        ],
    )
    author = _entity(db_session, project, entity_type="author", name="Ada")
    publication = _entity(db_session, project, entity_type="publication", name="Compiler Notes")
    fact = _entity(db_session, project, entity_type="authorship", name="Ada / Compiler Notes")
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=fact.id,
                to_entity_id=author.id,
                relationship_type="authorship_author",
                properties={},
            ),
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=fact.id,
                to_entity_id=publication.id,
                relationship_type="authorship_publication",
                properties={},
            ),
        ]
    )
    _tabular_contribution(db_session, table=authorships, mapping=mapping, entity=fact)
    db_session.commit()

    result = sync_source_defined_semantic_fact_lifts_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
        actor_id=None,
        materialize=False,
        project_existing=True,
    )
    db_session.commit()

    assert result.status == "projected"
    assert result.semantic_relationship_count == 1
    authored_edge = db_session.scalar(
        select(EntityRelationship).where(
            col(EntityRelationship.project_id) == project.id,
            col(EntityRelationship.relationship_type) == "authored",
        )
    )
    assert authored_edge is not None
    assert authored_edge.from_entity_id == author.id
    assert authored_edge.to_entity_id == publication.id


def test_semantic_fact_lift_relationship_cache_uses_exact_edge_keys(
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity_types(db_session, project, ["author", "publication"])
    author_a = _entity(db_session, project, entity_type="author", name="Author A")
    author_b = _entity(db_session, project, entity_type="author", name="Author B")
    publication_a = _entity(db_session, project, entity_type="publication", name="Publication A")
    publication_b = _entity(db_session, project, entity_type="publication", name="Publication B")
    requested_keys = {
        (author_a.id, publication_a.id, "authored"),
        (author_b.id, publication_b.id, "authored"),
    }
    db_session.add_all(
        [
            _relationship(project, author_a, publication_a, "authored"),
            _relationship(project, author_b, publication_b, "authored"),
            _relationship(project, author_a, publication_b, "authored"),
            _relationship(project, author_b, publication_a, "authored"),
        ]
    )
    db_session.commit()

    cache = {}
    preload_relationship_cache(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        relationship_keys=requested_keys,
        relationship_cache=cache,
    )

    assert set(cache) == requested_keys


def _seed_entity_types(session: Session, project: Project, names: list[str]) -> None:
    for name in names:
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.replace("_", " ").title(),
                properties=[],
            )
        )
    session.commit()


def _datatable(
    session: Session,
    project: Project,
    *,
    name: str,
    source_path: str,
    columns: list[dict[str, Any]],
) -> DataTable:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"test_{name.lower().replace(' ', '_')}",
        source_path=source_path,
        source_filename=f"{name.lower().replace(' ', '_')}.csv",
        columns=columns,
        row_count=1,
    )
    session.add(table)
    session.commit()
    return table


def _columns(*names: str) -> list[dict[str, Any]]:
    return [{"name": name, "type": "TEXT"} for name in names]


def _profile(session: Session, table: DataTable, *, row_count: int) -> TabularOntologyProfile:
    profile = TabularOntologyProfile(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        schema_fingerprint=schema_fingerprint(table),
        profile_fingerprint=f"profile-{table.id}",
        row_count=row_count,
        column_profiles=[
            {"name": str(column["name"]), "property_type": "string", "row_count": row_count}
            for column in table.columns
        ],
        candidate_keys=[],
        candidate_relationships=[],
        glossary_matches=[],
        warnings=[],
    )
    session.add(profile)
    session.commit()
    return profile


def _mapping_without_lift(
    session: Session,
    table: DataTable,
    *,
    relationship_mappings: list[dict[str, Any]],
) -> TabularOntologyMapping:
    mapping_config = {
        "entity_type": "authorship",
        "display_name": "Authorship",
        "identity_columns": ["work_id", "author_id", "institution_id"],
        "name_column": None,
        "name_template": "{author_name} / {work_title}",
        "property_mappings": [
            {"property": "author_name", "column": "author_name", "type": "string"},
            {"property": "publication_year", "column": "publication_year", "type": "number"},
        ],
        "relationship_mappings": relationship_mappings,
        "semantic_fact_lifts": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "row_per_entity",
        "allow_blank_identity_values": True,
    }
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Authorship",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=mapping_config,
    )
    session.add(mapping)
    session.commit()
    return mapping


def _entity(session: Session, project: Project, *, entity_type: str, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties={},
    )
    session.add(entity)
    session.flush()
    return entity


def _relationship(
    project: Project,
    from_entity: Entity,
    to_entity: Entity,
    relationship_type: str,
) -> EntityRelationship:
    return EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type=relationship_type,
        properties={},
    )


def _tabular_contribution(
    session: Session,
    *,
    table: DataTable,
    mapping: TabularOntologyMapping,
    entity: Entity,
) -> EntityTabularContribution:
    run = TabularOntologyMaterializationRun(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=schema_fingerprint(table),
        status="completed",
        row_count=1,
        entity_count=1,
    )
    session.add(run)
    session.flush()
    contribution = EntityTabularContribution(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        materialization_run_id=run.id,
        entity_id=entity.id,
        row_key="row-1",
        source_columns={},
        identity_values={"work_id": "W1", "author_id": "A1", "institution_id": ""},
    )
    session.add(contribution)
    session.flush()
    return contribution
