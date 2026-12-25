"""A table purge must not hydrate ORM rows per contribution or per entity.

Purging the ontology of a table with a six-figure row count ran for tens of
minutes. The deletes were already
set-based; the cost was materializing every contribution AND every candidate
entity as tracked ORM objects, then shipping their ids back as giant IN
lists. These pin the shape that made it fast, because the symptom (slow, but
correct) is invisible to every behavioral test.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.purge.core import purge_connector_ontology
from backend.core.ontology.purge.targets import collect_direct_purge_targets
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)

pytestmark = pytest.mark.unit


def _tenant_filter(stmt, model, tenant_id):
    tenant_col = col(model.tenant_id)
    if tenant_id is None:
        return stmt.where(tenant_col.is_(None))
    from sqlalchemy import or_

    return stmt.where(or_(tenant_col == tenant_id, tenant_col.is_(None)))


def _mapping_and_run(
    session: Session, project: Project, table: DataTable
) -> tuple[uuid.UUID, uuid.UUID]:
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"map-{table.display_name}",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "person"},
    )
    session.add(mapping)
    session.flush()
    run = TabularOntologyMaterializationRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status="completed",
    )
    session.add(run)
    session.flush()
    return mapping.id, run.id


def _seed(session: Session, project: Project, *, entities: int) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Roster",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=entities,
    )
    session.add(table)
    session.flush()
    mapping_id, run_id = _mapping_and_run(session, project, table)
    for index in range(entities):
        entity = Entity(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Person {index}",
            properties={},
            source_documents=[],
        )
        session.add(entity)
        session.flush()
        session.add(
            EntityTabularContribution(
                id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=table.id,
                mapping_id=mapping_id,
                materialization_run_id=run_id,
                entity_id=entity.id,
                row_key=f"row-{index}",
            )
        )
    session.commit()
    return table


def test_contribution_scan_returns_rows_not_orm_objects(
    db_session: Session, project: Project
) -> None:
    table = _seed(db_session, project, entities=5)

    targets = collect_direct_purge_targets(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        doc_ids=[],
        table_ids=[table.id],
        tenant_filter=_tenant_filter,
    )

    assert len(targets.tabular_contributions) == 5
    row = targets.tabular_contributions[0]
    # Column projection, not hydration: the consumers only read these
    # attributes, and tracked ORM objects cost identity-map churn per row.
    assert not isinstance(row, EntityTabularContribution)
    assert row.id is not None and row.entity_id is not None


def test_table_purge_archives_without_hydrating_entities(
    db_session: Session, project: Project
) -> None:
    table = _seed(db_session, project, entities=5)
    # Capture scalars BEFORE expunging: the assertion is about what the
    # purge itself pulls into the identity map, so the map must start clean.
    table_id = table.id
    project_id = project.id
    project_tenant_id = project.tenant_id
    entity_ids = set(
        db_session.exec(select(Entity.id).where(col(Entity.project_id) == project_id)).all()
    )
    db_session.expunge_all()

    stats = purge_connector_ontology(
        db_session,
        project_id=project_id,
        tenant_id=project_tenant_id,
        document_ids=[],
        document_chunk_ids=[],
        datatable_ids=[table_id],
        dry_run=False,
    )
    db_session.commit()

    assert stats.entities_archived == 5
    # A table purge rewrites no source_documents, so it must never pull
    # Entity ORM rows into the session just to stamp archived_at.
    hydrated = [obj for obj in db_session.identity_map.values() if isinstance(obj, Entity)]
    assert hydrated == [], "table purge hydrated Entity ORM rows"

    remaining = db_session.exec(
        select(Entity.id)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.archived_at).is_(None))
    ).all()
    assert set(remaining) == set()
    assert entity_ids  # sanity: the fixture actually created entities


def test_entity_with_another_contribution_survives(db_session: Session, project: Project) -> None:
    """The rule the speed work must not break: archive only when this was
    the entity's LAST contribution."""
    table = _seed(db_session, project, entities=2)
    other_table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Other",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=1,
    )
    db_session.add(other_table)
    db_session.flush()
    other_mapping_id, other_run_id = _mapping_and_run(db_session, project, other_table)
    shared = db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).first()
    db_session.add(
        EntityTabularContribution(
            id=uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=other_table.id,
            mapping_id=other_mapping_id,
            materialization_run_id=other_run_id,
            entity_id=shared.id,
            row_key="shared-row",
        )
    )
    db_session.commit()
    shared_id = shared.id

    stats = purge_connector_ontology(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        document_ids=[],
        document_chunk_ids=[],
        datatable_ids=[table.id],
        dry_run=False,
    )
    db_session.commit()

    assert stats.entities_archived == 1
    survivor = db_session.get(Entity, shared_id)
    assert survivor is not None and survivor.archived_at is None
