from __future__ import annotations

import uuid

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping


def test_accuracy_audit_classifies_source_mapping_composite_key_coverage(
    db_session: Session,
    project: Project,
) -> None:
    table, mapping = _source_mapping(db_session, project)
    covered = _source_entity(
        project,
        table_id=table.id,
        name="Covered submission",
        identity={"application_number": "BLA125469", "submission_number": "7"},
    )
    covered.source_mapping_id = mapping.id
    covered.source_identity_key = "source-key-covered"
    unexplained = _source_entity(
        project,
        table_id=table.id,
        name="Unexplained submission",
        identity={"application_number": "BLA125469", "submission_number": ""},
    )
    unexplained.source_mapping_id = mapping.id
    contract = ir.ensure_source_defined_resolution_contract_for_mapping(
        db_session,
        mapping=mapping,
        tenant_id=project.tenant_id,
    )
    contract.hard_identifier_namespaces = ["fda_application_number"]
    db_session.add_all([covered, unexplained, contract])
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["regulatory_submission"],
        sample_size=5,
    )

    row = payload["entity_types"][0]
    assert row["missing_entity_unique_claim_breakdown"] == {
        "missing_entities": 2,
        "source_mapping_entities": 2,
        "scoped_unresolved_target_entities": 0,
        "source_mapping_composite_key_entities": 1,
        "source_mapping_unexplained_entities": 1,
        "document_entities": 0,
        "document_duplicate_name_blocks": 0,
        "document_duplicate_name_entities": 0,
        "semantic_or_unscoped_entities": 0,
    }
    assert {"reason": "missing_entity_unique_claims", "count": 1} in row[
        "why_not_merged"
    ]
    assert {"reason": "missing_complete_source_key", "count": 1} in row["why_not_merged"]


def _source_mapping(
    session: Session,
    project: Project,
) -> tuple[DataTable, TabularOntologyMapping]:
    identity_columns = ["application_number", "submission_number"]
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="regulatory_submission source",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": column, "type": "TEXT"} for column in identity_columns],
        row_count=0,
        source_filename="regulatory_submission.csv",
    )
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="regulatory_submission mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": "regulatory_submission",
            "identity_columns": identity_columns,
            "name_column": None,
            "property_mappings": [],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
            "identity_resolution": {"composite_from_identity_columns": True},
        },
    )
    session.add_all([table, mapping])
    session.commit()
    session.refresh(table)
    session.refresh(mapping)
    return table, mapping


def _source_entity(
    project: Project,
    *,
    table_id: uuid.UUID,
    name: str,
    identity: dict[str, str],
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="regulatory_submission",
        canonical_name=name,
        aliases=[],
        properties={"_tabular": {"identity": identity}},
        mention_count=1,
        source_asset_kind="datatable",
        source_asset_id=table_id,
    )
