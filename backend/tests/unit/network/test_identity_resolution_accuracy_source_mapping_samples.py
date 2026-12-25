from __future__ import annotations

import uuid

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping


def test_accuracy_audit_bounds_source_mapping_details(
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name="Semaglutide review",
            aliases=[],
            properties={},
            mention_count=1,
        )
    )
    for column in ("doi", "pmid", "openalex_work_id"):
        _source_mapping(
            db_session,
            project,
            entity_type="publication",
            identity_columns=[column],
            identity_resolution={
                "identifier_claims": [
                    {"namespace": column, "column": column, "role": "entity_unique"}
                ],
            },
        )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["publication"],
        sample_size=1,
    )

    source_mappings = payload["entity_types"][0]["source_mappings"]
    assert source_mappings["active_mapping_count"] == 3
    assert source_mappings["source_defined_mapping_count"] == 3
    assert source_mappings["expected_identifier_namespaces"] == [
        "doi",
        "openalex_work_id",
        "pmid",
    ]
    assert len(source_mappings["mappings"]) == 1
    assert source_mappings["mapping_sample_size"] == 1
    assert source_mappings["mappings_truncated"] == 2


def _source_mapping(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    identity_columns: list[str],
    identity_resolution: dict,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"{entity_type} source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": column, "type": "TEXT"} for column in identity_columns],
        row_count=0,
        source_filename=f"{entity_type}.csv",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{entity_type} mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": entity_type,
            "identity_columns": identity_columns,
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "identity_resolution": identity_resolution,
        },
    )
    session.add_all([table, mapping])
    session.flush()
