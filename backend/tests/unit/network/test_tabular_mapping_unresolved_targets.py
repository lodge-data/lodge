"""Tests for source-defined unresolved relationship endpoint projection."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.sources.openalex import _openalex_mapping_config
from backend.tests.support.row_stream_helpers import fake_open_row_stream

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def test_openalex_authorship_template_scopes_missing_author_targets(
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity_types(db_session, project, ["author", "publication", "authorship"])
    _seed_relationship_types(
        db_session,
        project,
        [
            ("authorship_author", "authorship", "author"),
            ("authorship_publication", "authorship", "publication"),
            ("authored", "author", "publication"),
        ],
    )
    authors = _datatable(
        db_session,
        project,
        name="OpenAlex Authors",
        source_path="openalex://unresolved/authors",
        columns=_columns("author_id", "display_name"),
        row_count=0,
    )
    works = _datatable(
        db_session,
        project,
        name="OpenAlex Works",
        source_path="openalex://unresolved/works",
        columns=_columns("work_id", "title"),
    )
    authorships = _datatable(
        db_session,
        project,
        name="OpenAlex Authorships",
        source_path="openalex://unresolved/authorships",
        columns=_columns(
            "work_id",
            "author_id",
            "institution_id",
            "work_title",
            "author_name",
            "author_position",
        ),
    )
    _mapping(
        db_session,
        authors,
        entity_type="author",
        identity_columns=["author_id"],
        name_column="display_name",
    )
    work_mapping = _mapping(
        db_session,
        works,
        entity_type="publication",
        identity_columns=["work_id"],
        name_column="title",
    )
    _target_contribution(
        db_session,
        table=works,
        mapping=work_mapping,
        entity=_entity(db_session, project, entity_type="publication", name="Paper"),
        identity={"work_id": "W1"},
    )
    _target_contribution(
        db_session,
        table=works,
        mapping=work_mapping,
        entity=_entity(db_session, project, entity_type="publication", name="Second Paper"),
        identity={"work_id": "W2"},
    )
    config = _openalex_mapping_config(
        db_session,
        datatable=authorships,
        profile=SimpleNamespace(
            column_profiles=[
                {"name": column["name"], "property_type": "string"}
                for column in authorships.columns
            ]
        ),
        tenant_id=project.tenant_id,
    )
    assert config is not None
    author_relationship = next(
        rel
        for rel in config["relationship_mappings"]
        if rel["target_datatable_id"] == str(authors.id)
    )
    assert author_relationship["unresolved_target_policy"]["mode"] == "scoped_entity"
    mapping = _mapping_from_config(db_session, authorships, config)

    _materialize_with_rows(
        db_session,
        mapping=mapping,
        table=authorships,
        rows=[
            {
                "work_id": "W1",
                "author_id": "",
                "institution_id": "",
                "work_title": "Paper",
                "author_name": "Ada Lovelace",
                "author_position": "first",
            },
            {
                "work_id": "W2",
                "author_id": "",
                "institution_id": "",
                "work_title": "Second Paper",
                "author_name": "Ada Lovelace",
                "author_position": "first",
            },
        ],
    )
    fallback_authors = list(
        db_session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project.id,
                col(Entity.entity_type) == "author",
                col(Entity.canonical_name) == "Ada Lovelace",
            )
        ).all()
    )
    assert len(fallback_authors) == 2
    assert {
        author.properties["_tabular"]["identity"]["work_id"] for author in fallback_authors
    } == {"W1", "W2"}
    assert all(
        author.properties["_tabular"]["unresolved_target"] is True for author in fallback_authors
    )
    author_edges = list(
        db_session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.project_id) == project.id,
                col(EntityRelationship.relationship_type) == "authorship_author",
            )
        ).all()
    )
    assert len(author_edges) == 2
    assert {edge.to_entity_id for edge in author_edges} == {
        author.id for author in fallback_authors
    }


def test_unresolved_target_policy_reuses_scoped_endpoint_on_rerun(
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity_types(db_session, project, ["author", "publication", "authorship"])
    _seed_relationship_types(
        db_session,
        project,
        [
            ("authorship_author", "authorship", "author"),
            ("authorship_publication", "authorship", "publication"),
            ("authored", "author", "publication"),
        ],
    )
    authors = _datatable(
        db_session,
        project,
        name="OpenAlex Authors Reuse",
        source_path="openalex://unresolved-reuse/authors",
        columns=_columns("author_id", "display_name"),
        row_count=0,
    )
    works = _datatable(
        db_session,
        project,
        name="OpenAlex Works Reuse",
        source_path="openalex://unresolved-reuse/works",
        columns=_columns("work_id", "title"),
    )
    authorships = _datatable(
        db_session,
        project,
        name="OpenAlex Authorships Reuse",
        source_path="openalex://unresolved-reuse/authorships",
        columns=_columns(
            "work_id",
            "author_id",
            "institution_id",
            "work_title",
            "author_name",
            "author_position",
        ),
    )
    _mapping(
        db_session,
        authors,
        entity_type="author",
        identity_columns=["author_id"],
        name_column="display_name",
    )
    work_mapping = _mapping(
        db_session,
        works,
        entity_type="publication",
        identity_columns=["work_id"],
        name_column="title",
    )
    _target_contribution(
        db_session,
        table=works,
        mapping=work_mapping,
        entity=_entity(db_session, project, entity_type="publication", name="Paper"),
        identity={"work_id": "W1"},
    )
    config = _openalex_mapping_config(
        db_session,
        datatable=authorships,
        profile=SimpleNamespace(
            column_profiles=[
                {"name": column["name"], "property_type": "string"}
                for column in authorships.columns
            ]
        ),
        tenant_id=project.tenant_id,
    )
    assert config is not None
    mapping = _mapping_from_config(db_session, authorships, config)
    rows = [
        {
            "work_id": "W1",
            "author_id": "",
            "institution_id": "",
            "work_title": "Paper",
            "author_name": "Ada Lovelace",
            "author_position": "first",
        }
    ]

    _materialize_with_rows(db_session, mapping=mapping, table=authorships, rows=rows)
    first_author = db_session.scalar(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.entity_type) == "author",
            col(Entity.canonical_name) == "Ada Lovelace",
        )
    )
    assert first_author is not None
    first_author.source_asset_kind = "datatable"
    first_author.source_asset_id = authorships.id
    db_session.add(first_author)
    db_session.commit()
    _materialize_with_rows(db_session, mapping=mapping, table=authorships, rows=rows)
    db_session.refresh(first_author)
    assert first_author.archived_at is None
    fallback_authors = list(
        db_session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project.id,
                col(Entity.entity_type) == "author",
                col(Entity.canonical_name) == "Ada Lovelace",
            )
        ).all()
    )
    assert [author.id for author in fallback_authors] == [first_author.id]
    author_edges = list(
        db_session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.project_id) == project.id,
                col(EntityRelationship.relationship_type) == "authorship_author",
            )
        ).all()
    )
    assert len(author_edges) == 1
    assert author_edges[0].to_entity_id == first_author.id


def _materialize_with_rows(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    table: DataTable,
    rows: list[dict[str, Any]],
) -> None:

    project = session.get(Project, table.project_id)
    assert project is not None
    original_read_rows = tabular_mapping.open_row_stream
    tabular_mapping.open_row_stream = fake_open_row_stream(rows)
    try:
        run = tabular_mapping.materialize_tabular_ontology_mapping(
            session,
            mapping=mapping,
            datatable=table,
            tenant_id=table.tenant_id,
            actor_id=project.owner_id,
            allow_stale_schema=True,
        )
    finally:
        tabular_mapping.open_row_stream = original_read_rows
    session.commit()
    assert run.status == "completed", run.failures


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


def _seed_relationship_types(
    session: Session,
    project: Project,
    rows: list[tuple[str, str, str]],
) -> None:
    for name, from_type, to_type in rows:
        session.add(
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.replace("_", " ").title(),
                from_entity_type=from_type,
                to_entity_type=to_type,
                cardinality="many_to_many",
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
    row_count: int = 1,
) -> DataTable:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"test_{name.lower().replace(' ', '_')}",
        source_path=source_path,
        source_filename=f"{name.lower().replace(' ', '_')}.csv",
        columns=columns,
        row_count=row_count,
    )
    session.add(table)
    session.commit()
    return table


def _columns(*names: str) -> list[dict[str, Any]]:
    return [{"name": name, "type": "TEXT"} for name in names]


def _mapping(
    session: Session,
    table: DataTable,
    *,
    entity_type: str,
    identity_columns: list[str],
    name_column: str | None,
) -> TabularOntologyMapping:
    return _mapping_from_config(
        session,
        table,
        {
            "entity_type": entity_type,
            "display_name": entity_type.replace("_", " ").title(),
            "identity_columns": identity_columns,
            "name_column": name_column,
            "property_mappings": [],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
            "aggregation": "row_per_entity",
        },
    )


def _mapping_from_config(
    session: Session,
    table: DataTable,
    config: dict[str, Any],
) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=str(config["display_name"]),
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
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


def _target_contribution(
    session: Session,
    *,
    table: DataTable,
    mapping: TabularOntologyMapping,
    entity: Entity,
    identity: dict[str, Any],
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
        row_key=_row_key(table.id, identity),
        source_columns=identity,
        identity_values=identity,
    )
    session.add(contribution)
    session.commit()
    return contribution
