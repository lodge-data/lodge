"""Contract tests for SQL execution DataTable ontology defaults."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.service import (
    CONTRACT_MODE_DISABLED,
    compile_ontology_contract,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint

pytestmark = pytest.mark.unit


def test_unmapped_sql_execution_output_contract_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="tmp_counts",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "asset", "type": "TEXT"}, {"name": "row_count", "type": "INTEGER"}],
        row_count=5,
        source_filename="exec_project_sql:tmp_counts",
    )
    db_session.add(table)
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )

    assert contract.mode == CONTRACT_MODE_DISABLED
    assert contract.status == "disabled"
    assert contract.blocking_errors == ()


def test_mapped_sql_execution_output_contract_stays_configured(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="derived_evidence",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "evidence_id", "type": "TEXT"}],
        row_count=5,
        source_filename="exec_project_sql:derived_evidence",
    )
    db_session.add(table)
    db_session.flush()
    fingerprint = schema_fingerprint(table)
    db_session.add(
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            version=1,
            status="active",
            name="Derived Evidence",
            schema_fingerprint=fingerprint,
            mapping_config={
                "entity_type": "derived_evidence",
                "identity_columns": ["evidence_id"],
                "schema_fingerprint": fingerprint,
                "relationship_mappings": [],
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="derived_evidence",
        )
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )

    assert contract.mode != CONTRACT_MODE_DISABLED
    assert contract.status == "ready"
    assert contract.blocking_errors == ()
    assert contract.emitted_entity_types == ("derived_evidence",)
