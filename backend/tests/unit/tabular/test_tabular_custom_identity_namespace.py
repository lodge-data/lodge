from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.validation.core import (
    validate_tabular_ontology_mapping,
)


def test_registered_custom_namespace_is_valid_for_tabular_claims(
    db_session: Session,
    project: Project,
) -> None:
    datatable = _datatable(db_session, project)
    db_session.add(
        IdentityNamespace(
            tenant_id=project.tenant_id,
            name="supplier_record_id",
            display_name="Supplier Record ID",
            value_kind="string",
            active=True,
            metadata_json={},
        )
    )
    db_session.commit()

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=datatable,
        tenant_id=project.tenant_id,
        mapping_config=_mapping_config(datatable, "supplier_record_id"),
    )

    assert validation.entity_type == "supplier"


def test_unregistered_custom_namespace_is_rejected_for_tabular_claims(
    db_session: Session,
    project: Project,
) -> None:
    datatable = _datatable(db_session, project)

    with pytest.raises(MappingValidationError, match="unknown identity namespace"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=datatable,
            tenant_id=project.tenant_id,
            mapping_config=_mapping_config(datatable, "missing_supplier_record_id"),
        )


@pytest.mark.parametrize(
    ("tenant_id", "active"),
    [
        (uuid.uuid4(), True),
        (None, False),
    ],
)
def test_unavailable_custom_namespace_is_rejected_for_tabular_claims(
    db_session: Session,
    project: Project,
    tenant_id: uuid.UUID | None,
    active: bool,
) -> None:
    datatable = _datatable(db_session, project)
    db_session.add(
        IdentityNamespace(
            tenant_id=tenant_id or project.tenant_id,
            name="supplier_record_id",
            display_name="Supplier Record ID",
            value_kind="string",
            active=active,
            metadata_json={},
        )
    )
    db_session.commit()

    with pytest.raises(MappingValidationError, match="unknown identity namespace"):
        validate_tabular_ontology_mapping(
            db_session,
            datatable=datatable,
            tenant_id=project.tenant_id,
            mapping_config=_mapping_config(datatable, "supplier_record_id"),
        )


def _datatable(session: Session, project: Project) -> DataTable:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="supplier",
            display_name="Supplier",
            properties=[],
        )
    )
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Suppliers",
        pg_table_name=f"data_{uuid.uuid4().hex[:16]}",
        columns=[
            {"name": "supplier_id", "type": "TEXT"},
            {"name": "supplier_name", "type": "TEXT"},
        ],
        row_count=1,
        source_filename="suppliers.csv",
    )
    session.add(datatable)
    session.commit()
    session.refresh(datatable)
    return datatable


def _mapping_config(datatable: DataTable, namespace: str) -> dict[str, object]:
    return {
        "entity_type": "supplier",
        "display_name": "Supplier",
        "aggregation": "row_per_entity",
        "identity_columns": ["supplier_id"],
        "name_column": "supplier_name",
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(datatable),
        "identity_resolution": {
            "strategy": "deterministic_only",
            "identifier_claims": [
                {
                    "namespace": namespace,
                    "column": "supplier_id",
                    "role": "entity_unique",
                }
            ],
        },
    }
