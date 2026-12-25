"""Identity-quality gates for row/fact tabular ontology mappings."""

from __future__ import annotations

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping import (
    MappingValidationError,
    schema_fingerprint,
    validate_tabular_ontology_mapping,
)

pytestmark = pytest.mark.integration


def _seed_entity_type(session: Session, project: Project, name: str) -> None:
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
    rows: list[dict[str, object]],
    *,
    name: str,
) -> DataTable:
    table = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name=name,
        df=pd.DataFrame(rows),
        source_filename=f"{name}.csv",
    )
    session.refresh(table)
    return table


def _mapping_config(
    table: DataTable,
    *,
    entity_type: str,
    identity_resolution: dict | None = None,
) -> dict[str, object]:
    config: dict[str, object] = {
        "entity_type": entity_type,
        "display_name": entity_type.replace("_", " ").title(),
        "aggregation": "row_per_entity",
        "identity_columns": ["source_key"],
        "name_column": None,
        "name_template": "{source_key}: {value}",
        "property_mappings": [{"property": "value", "column": "value", "type": "string"}],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    if identity_resolution is not None:
        config["identity_resolution"] = identity_resolution
    return config


def test_row_fact_identity_must_determine_projected_payload(
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity_type(db_session, project, "derived_evidence_record")
    table = _datatable(
        db_session,
        project,
        [
            {"source_key": "NCT-1", "value": "facility a"},
            {"source_key": "NCT-1", "value": "facility b"},
        ],
        name="identity quality divergent",
    )

    with pytest.raises(MappingValidationError, match="multiple distinct entity payloads"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=_mapping_config(table, entity_type="derived_evidence_record"),
        )


def test_row_fact_exact_duplicate_blocks_respect_source_defined_gate(
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity_type(db_session, project, "derived_evidence_record")
    table = _datatable(
        db_session,
        project,
        [{"source_key": "NCT-1", "value": "same evidence"} for _ in range(4)],
        name="identity quality gated",
    )

    with pytest.raises(MappingValidationError, match="max_duplicate_block_size=3"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=table,
            tenant_id=project.tenant_id,
            mapping_config=_mapping_config(
                table,
                entity_type="derived_evidence_record",
                identity_resolution={"activation_gates": {"max_duplicate_block_size": 3}},
            ),
        )


def test_row_fact_exact_duplicate_blocks_under_gate_can_validate(
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity_type(db_session, project, "derived_evidence_record")
    table = _datatable(
        db_session,
        project,
        [
            {"source_key": "NCT-1", "value": "same evidence"},
            {"source_key": "NCT-1", "value": "same evidence"},
        ],
        name="identity quality duplicate exact",
    )

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=_mapping_config(
            table,
            entity_type="derived_evidence_record",
            identity_resolution={"activation_gates": {"max_duplicate_block_size": 2}},
        ),
    )

    assert validation.identity_columns == ["source_key"]


def test_canonical_entity_mapping_is_not_forced_through_row_fact_gate(
    db_session: Session,
    project: Project,
) -> None:
    _seed_entity_type(db_session, project, "clinical_trial")
    table = _datatable(
        db_session,
        project,
        [
            {"source_key": "NCT-1", "value": "older label"},
            {"source_key": "NCT-1", "value": "newer label"},
        ],
        name="identity quality canonical",
    )

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=_mapping_config(table, entity_type="clinical_trial"),
    )

    assert validation.entity_type == "clinical_trial"
