"""Integration coverage for tabular provenance storage modes."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as service
import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DISABLED,
    EntityResolutionContract,
)
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.tabular_mapping import (
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
    validate_tabular_ontology_mapping,
)
from backend.tests.support.row_stream_helpers import fake_open_row_stream_by_table


def _columns(*names: str) -> list[dict[str, str]]:
    return [{"name": name, "type": "TEXT"} for name in names]


def _datatable(
    session: Session,
    project: Project,
    *,
    name: str,
    columns: list[dict[str, str]],
    pk_columns: list[str] | None = None,
    row_count: int = 0,
) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=columns,
        row_count=row_count,
        source_filename=f"{name}.csv",
        pk_columns=pk_columns,
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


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


def _mapping(
    session: Session,
    table: DataTable,
    *,
    property_provenance_mode: str | None,
    emit_identifier_claims: bool = False,
    extra_property_mappings: list[dict[str, str]] | None = None,
) -> TabularOntologyMapping:
    config = {
        "entity_type": "account",
        "display_name": "Account",
        "identity_columns": ["account_id"],
        "name_column": "account_name",
        "property_mappings": [
            {"property": "region", "column": "region", "type": "string"},
            {"property": "tier", "column": "tier", "type": "string"},
            *(extra_property_mappings or []),
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    if property_provenance_mode is not None:
        config["property_provenance_mode"] = property_provenance_mode
    if emit_identifier_claims:
        config["identity_resolution"] = {
            "identifier_claims": [
                {
                    "namespace": "openalex_work_id",
                    "column": "account_id",
                    "role": "entity_unique",
                    "confidence": 1.0,
                }
            ]
        }
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{table.display_name} mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _patch_rows(
    monkeypatch: pytest.MonkeyPatch,
    rows_by_table: dict[uuid.UUID, list[dict[str, Any]]],
) -> None:

    monkeypatch.setattr(
        service,
        "open_row_stream",
        fake_open_row_stream_by_table(rows_by_table),
    )


def test_row_provenance_mode_preserves_row_lineage_without_property_rows(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_entity_type(db_session, project, "account")
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name", "region", "tier"),
        pk_columns=["account_id"],
        row_count=2,
    )
    mapping = _mapping(db_session, table, property_provenance_mode="row")
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "account_id": "acct-1",
                    "account_name": "Acme",
                    "region": "NA",
                    "tier": "gold",
                },
                {
                    "account_id": "acct-2",
                    "account_name": "Beta",
                    "region": "EU",
                    "tier": "silver",
                },
            ]
        },
    )

    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "completed"
    assert run.entity_count == 2
    contributions = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.mapping_id) == mapping.id
            )
        ).all()
    )
    assert len(contributions) == 2
    first_contribution = next(
        contribution
        for contribution in contributions
        if contribution.identity_values == {"account_id": "acct-1"}
    )
    assert first_contribution.entity_id is not None
    assert first_contribution.relationship_id is None
    assert first_contribution.source_columns == {
        "account_id": "acct-1",
        "account_name": "Acme",
        "region": "NA",
        "tier": "gold",
    }
    assert first_contribution.identity_values == {"account_id": "acct-1"}
    assert first_contribution.projection_run_id is not None
    assert first_contribution.projector_id is not None
    assert first_contribution.write_scope is not None
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(EntityTabularContribution)
            .where(col(EntityTabularContribution.mapping_id) == mapping.id)
        )
        == 2
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(AssetEdge)
            .where(col(AssetEdge.upstream_kind) == "datatable")
            .where(col(AssetEdge.upstream_id) == table.id)
            .where(col(AssetEdge.downstream_kind) == "entity")
        )
        == 2
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.mapping_id) == mapping.id)
        )
        == 0
    )


def test_disabled_resolution_contract_defaults_to_row_provenance(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_entity_type(db_session, project, "account")
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="account",
            version=1,
            enabled=True,
            strategy=RESOLUTION_STRATEGY_DISABLED,
            hard_identifier_namespaces=[],
            weak_identifier_namespaces=[],
        )
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts Contract Row",
        columns=_columns("account_id", "account_name", "region", "tier"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(db_session, table, property_provenance_mode=None)
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "account_id": "acct-1",
                    "account_name": "Acme",
                    "region": "NA",
                    "tier": "gold",
                },
            ]
        },
    )

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=mapping.mapping_config,
    )
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert validation.property_provenance_mode == "row"
    assert run.status == "completed"
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.mapping_id) == mapping.id)
        )
        == 0
    )


def test_explicit_property_provenance_mode_overrides_disabled_contract_default(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_entity_type(db_session, project, "account")
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="account",
            version=1,
            enabled=True,
            strategy=RESOLUTION_STRATEGY_DISABLED,
            hard_identifier_namespaces=[],
            weak_identifier_namespaces=[],
        )
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts Contract Property",
        columns=_columns("account_id", "account_name", "region", "tier"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        property_provenance_mode="property",
    )
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "account_id": "acct-1",
                    "account_name": "Acme",
                    "region": "NA",
                    "tier": "gold",
                },
            ]
        },
    )

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=mapping.mapping_config,
    )
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert validation.property_provenance_mode == "property"
    assert run.status == "completed"
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(OntologyPropertyProvenance)
            .where(col(OntologyPropertyProvenance.mapping_id) == mapping.id)
        )
        > 0
    )


def test_property_provenance_is_complete_across_row_batches(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_entity_type(db_session, project, "account")
    table = _datatable(
        db_session,
        project,
        name="Batched Accounts",
        columns=_columns("account_id", "account_name", "region", "tier"),
        pk_columns=["account_id"],
        row_count=5,
    )
    mapping = _mapping(db_session, table, property_provenance_mode="property")
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "account_id": f"acct-{index}",
                    "account_name": f"Account {index}",
                    "region": "NA",
                    "tier": "gold",
                }
                for index in range(5)
            ]
        },
    )
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 2)
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert run.status == "completed"
    assert run.entity_count == 5
    provenance_count = db_session.scalar(
        select(func.count())
        .select_from(OntologyPropertyProvenance)
        .where(col(OntologyPropertyProvenance.mapping_id) == mapping.id)
    )
    assert provenance_count == 20


def test_row_provenance_contract_materializes_entity_projection(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_entity_type(db_session, project, "account")
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "account_name", "region", "tier"),
        pk_columns=["account_id"],
        row_count=2,
    )
    mapping = _mapping(
        db_session,
        table,
        property_provenance_mode="row",
    )
    _patch_rows(
        monkeypatch,
        {
            table.id: [
                {
                    "account_id": "acct-1",
                    "account_name": "Acme",
                    "region": "NA",
                    "tier": "gold",
                },
                {
                    "account_id": "acct-2",
                    "account_name": "Beta",
                    "region": "EU",
                    "tier": "silver",
                },
            ]
        },
    )

    validation = validate_tabular_ontology_mapping(
        db_session,
        datatable=table,
        tenant_id=project.tenant_id,
        mapping_config=mapping.mapping_config,
    )
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )

    assert validation.property_provenance_mode == "row"
    assert run.status == "completed"
    assert run.entity_count == 2
