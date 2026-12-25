"""A mapping that declares its identity does not wait on a resolution contract.

The mapping's build writes that contract. Demanding it first blocked the build
(and every sync-triggered refresh) that would have created it.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.service import compile_ontology_contract
from backend.modules.ontology.tabular_mapping import schema_fingerprint

pytestmark = pytest.mark.integration


def _mapped_table(
    db_session: Session, project: Project, mapping_config: dict[str, Any]
) -> uuid.UUID:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Build units",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "serial", "type": "TEXT"}, {"name": "note", "type": "TEXT"}],
        row_count=680,
    )
    db_session.add(table)
    db_session.flush()
    current_schema = schema_fingerprint(table)
    db_session.add(
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            version=1,
            status="active",
            name="Build unit",
            schema_fingerprint=current_schema,
            mapping_config={"schema_fingerprint": current_schema, **mapping_config},
        )
    )
    db_session.commit()
    return table.id


def _resolution_component(db_session: Session, project: Project, table_id: uuid.UUID) -> Any:
    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table_id,
        target_asset_key="tabular_ontology",
    )
    component = next(
        component
        for component in contract.components
        if component.key == "entity_resolution:build_unit"
    )
    return contract, component


def test_mapping_with_identity_columns_needs_no_resolution_contract_before_its_build(
    db_session: Session, project: Project
) -> None:
    table_id = _mapped_table(
        db_session,
        project,
        {"entity_type": "build_unit", "identity_columns": ["serial"]},
    )

    contract, component = _resolution_component(db_session, project, table_id)

    assert component.status == "configured"
    assert "created when the mapping builds" in component.reason
    assert contract.blocking_errors == ()


def test_mapping_without_identity_still_needs_a_resolution_contract(
    db_session: Session, project: Project
) -> None:
    table_id = _mapped_table(db_session, project, {"entity_type": "build_unit"})

    contract, component = _resolution_component(db_session, project, table_id)

    assert component.status == "missing"
    assert contract.blocking_errors == (
        "No entity resolution contract is configured for build_unit.",
    )
