"""Materialization coverage for source-row identity columns."""

from __future__ import annotations

import pandas as pd
from sqlmodel import Session, col, select

from backend.core.tables.ingestion.core import (
    INTERNAL_ROW_ID_COLUMN,
    create_table_from_dataframe,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.tabular_mapping import (
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)


def test_materialization_reads_internal_row_id_when_used_for_identity(
    db_session: Session,
    project: Project,
) -> None:
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Derived Evidence",
        df=pd.DataFrame(
            [
                {"source_id": "trial-1", "label": "first evidence"},
                {"source_id": "trial-1", "label": "second evidence"},
            ]
        ),
        source_filename="derived-evidence.csv",
    )
    db_session.refresh(table)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="derived_evidence_record",
            display_name="Derived Evidence Record",
            properties=[],
        )
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Derived Evidence mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "derived_evidence_record",
            "display_name": "Derived Evidence Record",
            "identity_columns": ["source_id", INTERNAL_ROW_ID_COLUMN],
            "name_column": "label",
            "property_mappings": [{"property": "label", "column": "label", "type": "string"}],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "schema_fingerprint": schema_fingerprint(table),
        },
    )
    db_session.add(mapping)
    db_session.commit()

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    entities = list(
        db_session.scalars(
            select(Entity)
            .where(col(Entity.project_id) == project.id)
            .where(col(Entity.entity_type) == "derived_evidence_record")
            .order_by(col(Entity.canonical_name).asc())
        ).all()
    )

    assert run.status == "completed"
    assert run.failed_row_count == 0
    assert run.entity_count == 2
    assert [entity.canonical_name for entity in entities] == [
        "first evidence",
        "second evidence",
    ]
    assert all(
        entity.properties and entity.properties["_tabular"]["identity"][INTERNAL_ROW_ID_COLUMN]
        for entity in entities
    )


def test_materialization_archives_stale_orphan_entities_from_prior_identity_shape(
    db_session: Session,
    project: Project,
) -> None:
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Derived Evidence",
        df=pd.DataFrame(
            [
                {"source_id": "trial-1", "label": "first evidence"},
                {"source_id": "trial-1", "label": "second evidence"},
            ]
        ),
        source_filename="derived-evidence.csv",
    )
    db_session.refresh(table)
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="derived_evidence_record",
            display_name="Derived Evidence Record",
            properties=[],
        )
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Derived Evidence mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "derived_evidence_record",
            "display_name": "Derived Evidence Record",
            "identity_columns": ["source_id", INTERNAL_ROW_ID_COLUMN],
            "name_column": "label",
            "property_mappings": [{"property": "label", "column": "label", "type": "string"}],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "schema_fingerprint": schema_fingerprint(table),
        },
    )
    db_session.add(mapping)
    db_session.flush()
    stale_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="derived_evidence_record",
        canonical_name="stale pre-row-id evidence",
        aliases=["stale pre-row-id evidence"],
        properties={
            "_tabular": {
                "mapping_id": str(mapping.id),
                "datatable_id": str(table.id),
                "row_key": "old-key",
                "identity": {"source_id": "trial-1"},
            }
        },
        mention_count=1,
        source_documents=[],
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=table.id,
        source_mapping_id=mapping.id,
        source_identity_key="old-key",
    )
    db_session.add(stale_entity)
    db_session.commit()

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()
    db_session.refresh(stale_entity)

    active_entities = list(
        db_session.scalars(
            select(Entity)
            .where(col(Entity.project_id) == project.id)
            .where(col(Entity.entity_type) == "derived_evidence_record")
            .where(col(Entity.archived_at).is_(None))
            .order_by(col(Entity.canonical_name).asc())
        ).all()
    )

    assert run.status == "completed"
    assert stale_entity.archived_at is not None
    assert [entity.canonical_name for entity in active_entities] == [
        "first evidence",
        "second evidence",
    ]
