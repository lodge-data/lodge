"""Admin ontology completeness endpoint tests."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from backend.api.admin_ontology.completeness.queries import (
    _latest_profiles,
    _latest_projection_runs,
    _latest_runs,
)
from backend.core import public_errors
from backend.core.tables.transactions import commit_snapshot
from backend.models.documents.documents import Document
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    EntityResolutionContract,
)
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
    TabularOntologyProfile,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.batch_context import OntologyContractBatchContext
from backend.modules.ontology.asset_contracts.service import compile_ontology_contract
from backend.modules.ontology.tabular_mapping import schema_fingerprint

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def active_fixture_tenant(db_session, project):
    # Exercise real storage/HTTP admission with a valid tenant identity.
    # The engine fixture seeds the default test tenant; this covers other schemas.
    if db_session.get(Tenant, project.tenant_id) is None:
        db_session.add(
            Tenant(
                id=project.tenant_id,
                name="Completeness test tenant",
                slug=f"completeness-{project.tenant_id.hex}",
                status="active",
            )
        )
        db_session.flush()


_COUNTED_STATEMENT_PREFIXES = ("SELECT", "INSERT", "UPDATE", "DELETE", "WITH")


@contextmanager
def _statement_capture(engine: Engine) -> Iterator[list[str]]:
    """Capture SELECT/DML statements executed on the engine."""

    statements: list[str] = []

    def _capture(conn, cursor, statement, parameters, context, executemany) -> None:
        first_word = statement.lstrip().split(None, 1)[0].upper() if statement.strip() else ""
        if first_word in _COUNTED_STATEMENT_PREFIXES:
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", _capture)


def _table(session: Session, project: Project, name: str) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"data_{project.id.hex[:8]}_{name}",
        columns=[{"name": "id", "type": "BIGINT"}, {"name": "value", "type": "BIGINT"}],
        row_count=0,
        source_filename=f"{name}.csv",
        status="active",
        pk_columns=["id"],
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


def _mapping(session: Session, table: DataTable) -> TabularOntologyMapping:
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name=f"{table.display_name} mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "thing",
            "identity_columns": ["id"],
            "property_mappings": [{"column": "value", "property": "value"}],
            "relationship_mappings": [],
            "schema_fingerprint": schema_fingerprint(table),
        },
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _commit(session: Session, table: DataTable, values: list[int], key: str) -> uuid.UUID:
    result = commit_snapshot(
        session,
        datatable_id=table.id,
        df=pd.DataFrame({"id": list(range(1, len(values) + 1)), "value": values}),
        schema_snapshot=table.columns,
        idempotency_key=key,
    )
    session.commit()
    session.refresh(table)
    return result.transaction_id


def test_completeness_reports_missing_current_and_stale_assets(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    missing = _table(db_session, project, "missing_ontology")
    current = _table(db_session, project, "current_ontology")
    stale = _table(db_session, project, "stale_ontology")

    current_tx = _commit(db_session, current, [10, 20], "current-seed")
    stale_tx = _commit(db_session, stale, [1], "stale-old")
    _commit(db_session, stale, [2], "stale-new")

    current_mapping = _mapping(db_session, current)
    stale_mapping = _mapping(db_session, stale)
    now = datetime.now(timezone.utc)
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="thing",
            strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            hard_identifier_namespaces=["doi"],
            enabled=True,
        )
    )
    db_session.add(
        TabularOntologyProfile(
            tenant_id=current.tenant_id,
            project_id=current.project_id,
            datatable_id=current.id,
            source_transaction_id=current.live_transaction_id,
            schema_fingerprint=schema_fingerprint(current),
            profile_fingerprint="profile-current",
            row_count=current.row_count,
            captured_at=now,
        )
    )
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=current.tenant_id,
            project_id=current.project_id,
            datatable_id=current.id,
            mapping_id=current_mapping.id,
            source_transaction_id=current_tx,
            schema_fingerprint=schema_fingerprint(current),
            status="completed",
            started_at=now,
            completed_at=now,
            row_count=2,
            entity_count=2,
            relationship_count=0,
            failed_row_count=0,
        )
    )
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=stale.tenant_id,
            project_id=stale.project_id,
            datatable_id=stale.id,
            mapping_id=stale_mapping.id,
            source_transaction_id=stale_tx,
            schema_fingerprint=schema_fingerprint(stale),
            status="completed",
            started_at=now,
            completed_at=now,
            row_count=1,
            entity_count=1,
            relationship_count=0,
            failed_row_count=0,
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/admin/ontology/completeness?project_id={project.id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"] == {
        "total_assets": 3,
        "mapped_assets": 2,
        "disabled_assets": 0,
        "contract_incomplete_assets": 0,
        "blocked_assets": 0,
        "needs_review_assets": 0,
        "missing_mapping_assets": 1,
        "never_materialized_assets": 0,
        "running_assets": 0,
        "failed_assets": 0,
        "stale_assets": 1,
        "partial_assets": 0,
        "up_to_date_assets": 1,
    }
    rows = {row["asset_id"]: row for row in body["assets"]}
    # A bare table with neither a mapping nor a configured extraction
    # path reads as "author a mapping", not as a document-extraction
    # contract complaint (the tabular path is the default for tables).
    assert rows[str(missing.id)]["status"] == "missing_mapping"
    assert "mapping" in rows[str(missing.id)]["reason"]
    assert rows[str(missing.id)]["missing_contract_items"] == ["entity_projection_config"]
    assert rows[str(current.id)]["status"] == "up_to_date"
    assert rows[str(current.id)]["resolution_modes"] == {"thing": "deterministic_only"}
    assert rows[str(current.id)]["profile_status"] == "current"
    assert rows[str(current.id)]["entity_count"] == 2
    assert rows[str(stale.id)]["status"] == "stale"
    assert "live transaction" in rows[str(stale.id)]["reason"]


def test_completeness_treats_row_agent_policy_as_configured_projection(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    table = _table(db_session, project, "discern_identities")
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode="terminal_only",
            metadata_json={
                "ontology_contract_mode": "entities_only",
                "tabular_entity_projection_mode": "agent_rows",
                "agent_entity_types": ["*"],
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/admin/ontology/completeness?project_id={project.id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"]["mapped_assets"] == 1
    assert body["summary"]["missing_mapping_assets"] == 0
    assert body["summary"]["never_materialized_assets"] == 1
    row = body["assets"][0]
    assert row["asset_id"] == str(table.id)
    assert row["status"] == "never_materialized"
    assert row["mapping_count"] == 0
    assert row["entity_types"] == ["*"]
    assert row["resolution_modes"] == {"*": "probabilistic_auto"}
    assert "no DataTable ontology projection has run" in row["reason"]


def test_completeness_trusts_matching_projection_transaction(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    table = _table(db_session, project, "row_agent_current")
    transaction_id = _commit(db_session, table, [42], "row-agent-current")
    completed_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode="terminal_only",
            metadata_json={
                "ontology_contract_mode": "entities_only",
                "tabular_entity_projection_mode": "agent_rows",
                "agent_entity_types": ["*"],
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
        )
    )
    db_session.add(
        OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            trigger_kind="event",
            projector_id=f"tabular_agent_entity_projector:{table.id}",
            write_scope=f"tabular-agent:{table.id}",
            status="completed",
            stage_statuses={
                "profile_consolidation": {
                    "status": "completed",
                    "details": {"profiles_available": 1},
                },
            },
            started_at=completed_at,
            completed_at=completed_at,
            metadata_json={
                "source_transaction_id": str(transaction_id),
                "entity_count": 1,
            },
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/admin/ontology/completeness?project_id={project.id}")

    assert response.status_code == 200, response.text
    row = response.json()["assets"][0]
    assert row["status"] == "up_to_date"
    assert row["reason"] == "Latest ontology projection consumed the current DataTable."
    assert row["entity_count"] == 1
    assert row["profile_status"] == "current"
    assert row["latest_profile_transaction_id"] == str(transaction_id)


def test_completeness_reports_completed_document_projection_current(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Evidence memo",
        source_path="memo.txt",
        processing_status="completed",
        chunk_count=1,
        updated_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
    )
    db_session.add(document)
    db_session.flush()
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=document.id,
            target_asset_key="entities",
            mode="immediate",
            metadata_json={
                "ontology_contract_mode": "entities_only",
                "entity_type_scope": "unbounded",
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
        )
    )
    projection_run = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="document",
        source_asset_id=document.id,
        trigger_kind="manual",
        projector_id="document_entity_projector",
        write_scope=f"document:{document.id}",
        status="completed",
        stage_statuses={"entity_projection": {"status": "completed"}},
        started_at=datetime(2026, 1, 1, 12, 1, tzinfo=timezone.utc),
        completed_at=datetime(2026, 1, 1, 12, 1, tzinfo=timezone.utc),
        # The dashboard reads the run's stamped counts; it never scans the
        # contribution tables at request time.
        entity_contribution_count=1,
    )
    db_session.add(projection_run)
    db_session.flush()
    db_session.add(
        OntologyEntityContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=document.id,
            contribution_key="memo:entity:1",
            extractor_id="document_entity_projector",
            entity_type="organization",
            entity_name="Example Org",
            projection_run_id=projection_run.id,
            write_scope=f"document:{document.id}",
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/admin/ontology/completeness?project_id={project.id}")

    assert response.status_code == 200, response.text
    row = response.json()["assets"][0]
    assert row["asset_id"] == str(document.id)
    assert row["status"] == "up_to_date", row["contract_reason"]
    assert row["entity_count"] == 1


def test_completeness_includes_legacy_tenantless_assets_for_tenant_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    assert project.tenant_id is not None
    legacy_table = DataTable(
        id=uuid.uuid4(),
        tenant_id=None,
        project_id=project.id,
        display_name="legacy_table",
        pg_table_name=f"data_{project.id.hex[:8]}_legacy",
        columns=[{"name": "id", "type": "BIGINT"}],
        row_count=1,
        source_filename="legacy.csv",
        status="active",
        pk_columns=["id"],
    )
    foreign_tenant_table = DataTable(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=project.id,
        display_name="foreign_table",
        pg_table_name=f"data_{project.id.hex[:8]}_foreign",
        columns=[{"name": "id", "type": "BIGINT"}],
        row_count=1,
        source_filename="foreign.csv",
        status="active",
        pk_columns=["id"],
    )
    db_session.add_all([legacy_table, foreign_tenant_table])
    db_session.flush()
    legacy_mapping = TabularOntologyMapping(
        tenant_id=None,
        project_id=project.id,
        datatable_id=legacy_table.id,
        version=1,
        status="active",
        name="legacy mapping",
        schema_fingerprint=schema_fingerprint(legacy_table),
        mapping_config={
            "entity_type": "thing",
            "identity_columns": ["id"],
            "property_mappings": [],
            "relationship_mappings": [],
        },
    )
    db_session.add(legacy_mapping)
    db_session.commit()

    response = admin_client.get(f"/api/admin/ontology/completeness?project_id={project.id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"]["total_assets"] == 1
    assert body["summary"]["mapped_assets"] == 1
    assert [row["asset_id"] for row in body["assets"]] == [str(legacy_table.id)]
    assert body["assets"][0]["mapping_count"] == 1


def _document(session: Session, project: Project, title: str) -> Document:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"{title}.txt",
        processing_status="completed",
        chunk_count=1,
    )
    session.add(document)
    session.flush()
    return document


def _relationship_type(
    session: Session,
    project: Project,
    name: str,
    from_type: str,
    to_type: str,
    *,
    inference_enabled: bool = True,
    deprecated: bool = False,
) -> RelationshipTypeDefinition:
    row = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name,
        from_entity_type=from_type,
        to_entity_type=to_type,
        cardinality="many_to_many",
        inference_enabled=inference_enabled,
        deprecated_at=datetime.now(timezone.utc) if deprecated else None,
    )
    session.add(row)
    return row


def _seed_every_compile_branch(
    db_session: Session, project: Project
) -> tuple[list[DataTable], list[Document]]:
    """Seed one project exercising every contract-compile branch.

    Covers asset-specific/kind/project/global projection policies, wildcard +
    typed resolution contracts (with a superseded version), active + stale +
    unreadable-inactive mappings, SQL-execution outputs, explicit relationship
    projectors, and enabled/deprecated/inference-disabled relationship types.
    """

    tables = [
        _table(db_session, project, "plain"),
        _table(db_session, project, "mapped"),
        _table(db_session, project, "stale_schema"),
        _table(db_session, project, "unreadable"),
        _table(db_session, project, "agent_rows"),
        _table(db_session, project, "policy_disabled"),
        _table(db_session, project, "contract_disabled"),
        _table(db_session, project, "sql_output"),
    ]
    (
        _plain,
        mapped,
        stale_schema,
        unreadable,
        agent_rows,
        policy_disabled,
        contract_disabled,
        sql_output,
    ) = tables
    sql_output.source_filename = "exec_project_sql:adhoc"
    db_session.add(sql_output)

    mapped_mapping = _mapping(db_session, mapped)
    mapped_mapping.mapping_config = {
        **mapped_mapping.mapping_config,
        "relationship_mappings": [{"relationship_type": "plays_for"}],
    }
    db_session.add(mapped_mapping)
    stale_mapping = _mapping(db_session, stale_schema)
    stale_mapping.schema_fingerprint = "stale-fingerprint"
    stale_mapping.mapping_config = {
        **stale_mapping.mapping_config,
        "schema_fingerprint": "stale-fingerprint",
    }
    db_session.add(stale_mapping)
    db_session.add(
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=unreadable.id,
            version=2,
            status="inactive",
            name="unreadable mapping (no health)",
            schema_fingerprint=schema_fingerprint(unreadable),
            mapping_config={"entity_type": "thing"},
        )
    )
    db_session.add(
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=unreadable.id,
            version=1,
            status="inactive",
            name="unreadable mapping",
            schema_fingerprint=schema_fingerprint(unreadable),
            mapping_config={
                "entity_type": "thing",
                "_source_health": {
                    "status": "unreadable",
                    "action": "deactivated_unreadable_source",
                    "reason": "source file was deleted",
                },
            },
        )
    )

    now = datetime.now(timezone.utc)
    policies = [
        # Global (project-free) fallback for tabular targets.
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=None,
            target_asset_key="tabular_ontology",
            mode="manual",
        ),
        # Project-wide policy overriding the global one.
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            target_asset_key="tabular_ontology",
            mode="terminal_only",
        ),
        # Kind-scoped policy overriding the project one.
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            target_asset_key="tabular_ontology",
            mode="immediate",
            metadata_json={"ontology_contract_mode": "entities_and_relationships"},
        ),
        # Asset-specific policies overriding everything above.
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=agent_rows.id,
            target_asset_key="tabular_ontology",
            mode="terminal_only",
            metadata_json={
                "ontology_contract_mode": "entities_only",
                "tabular_entity_projection_mode": "agent_rows",
                "agent_entity_types": ["person"],
            },
        ),
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=policy_disabled.id,
            target_asset_key="tabular_ontology",
            enabled=False,
        ),
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=contract_disabled.id,
            target_asset_key="tabular_ontology",
            mode="immediate",
            metadata_json={"ontology_contract_mode": "disabled"},
        ),
    ]
    # Stagger updated_at so the recency tie-break inside each precedence
    # level is deterministic and actually exercised.
    for index, policy in enumerate(policies):
        policy.updated_at = now - timedelta(minutes=index)
        db_session.add(policy)

    documents = [
        _document(db_session, project, "wildcard memo"),
        _document(db_session, project, "typed memo"),
    ]
    _doc_wildcard, doc_typed = documents
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=doc_typed.id,
            target_asset_key="entities",
            mode="immediate",
            metadata_json={
                "ontology_contract_mode": "entities_and_relationships",
                "allowed_entity_types": ["person", "team"],
                "allowed_relationship_types": ["plays_for"],
            },
        )
    )

    db_session.add_all(
        [
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="*",
                strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
            ),
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="thing",
                strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
                hard_identifier_namespaces=["doi"],
            ),
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="person",
                version=1,
                strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
            ),
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="person",
                version=2,
                strategy=RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            ),
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="ghost",
                strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
                enabled=False,
            ),
        ]
    )

    _relationship_type(db_session, project, "plays_for", "person", "team")
    _relationship_type(db_session, project, "mentors", "person", "person")
    _relationship_type(db_session, project, "owns", "org", "asset")
    _relationship_type(db_session, project, "retired_rel", "person", "team", deprecated=True)
    _relationship_type(db_session, project, "manual_rel", "person", "team", inference_enabled=False)
    db_session.commit()
    return tables, documents


def _compile_cases(
    tables: list[DataTable], documents: list[Document]
) -> list[tuple[AssetKind, uuid.UUID, str]]:
    return [
        *[(AssetKind.DATATABLE, table.id, "tabular_ontology") for table in tables],
        *[(AssetKind.DOCUMENT, document.id, "entities") for document in documents],
        # Unknown assets must compile to the same "missing" contracts.
        (AssetKind.DATATABLE, uuid.uuid4(), "tabular_ontology"),
        (AssetKind.DOCUMENT, uuid.uuid4(), "entities"),
    ]


@pytest.mark.parametrize("agent_active", [True, False])
def test_batch_context_compile_parity_across_all_branches(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    engine: Engine,
    project: Project,
    agent_active: bool,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: agent_active,
    )
    tables, documents = _seed_every_compile_branch(db_session, project)

    batch_context = OntologyContractBatchContext.load(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        documents=documents,
        datatables=tables,
    )
    cases = _compile_cases(tables, documents)
    baseline = {
        (kind, asset_id): compile_ontology_contract(
            db_session,
            project_id=project.id,
            source_asset_kind=kind,
            source_asset_id=asset_id,
            target_asset_key=target,
        )
        for kind, asset_id, target in cases
    }

    with _statement_capture(engine) as statements:
        contextual = {
            (kind, asset_id): compile_ontology_contract(
                db_session,
                project_id=project.id,
                source_asset_kind=kind,
                source_asset_id=asset_id,
                target_asset_key=target,
                batch_context=batch_context,
            )
            for kind, asset_id, target in cases
        }

    # Only the table whose mapping is pinned to an older schema reads the database:
    # its drift check validates the mapping's type against the registry.
    assert [re.search(r"FROM (\w+)", statement).group(1) for statement in statements] == [
        "entity_type_definitions",
        "ontology_schemas",
    ], statements
    for key, expected in baseline.items():
        actual = contextual[key]
        assert actual.components == expected.components, key
        assert actual.to_dict() == expected.to_dict(), key
        assert actual == expected, key

    # Sanity-check the seed really exercised distinct branches.
    first_component_statuses = {contract.components[0].status for contract in baseline.values()}
    assert {"missing", "configured", "stale", "blocked", "disabled"} <= (first_component_statuses)
    assert "disabled" in {contract.mode for contract in baseline.values()}
    assert any(contract.inferred_relationship_type_ids for contract in baseline.values())
    assert any(contract.relationship_projectors for contract in baseline.values())


def test_batch_context_parity_with_route_supplied_active_mappings(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    """load(active_mappings=...) must select and order exactly like the compiler."""

    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    tables, documents = _seed_every_compile_branch(db_session, project)
    # Fetch active mappings ordered like the route does (version desc only).
    active_mappings = list(
        db_session.scalars(
            select(TabularOntologyMapping)
            .where(TabularOntologyMapping.project_id == project.id)
            .where(TabularOntologyMapping.status == "active")
            .order_by(col(TabularOntologyMapping.version).desc())
        ).all()
    )
    with_mappings = OntologyContractBatchContext.load(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        documents=documents,
        datatables=tables,
        active_mappings=active_mappings,
    )
    without_mappings = OntologyContractBatchContext.load(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        documents=documents,
        datatables=tables,
    )
    for kind, asset_id, target in _compile_cases(tables, documents):
        assert compile_ontology_contract(
            db_session,
            project_id=project.id,
            source_asset_kind=kind,
            source_asset_id=asset_id,
            target_asset_key=target,
            batch_context=with_mappings,
        ) == compile_ontology_contract(
            db_session,
            project_id=project.id,
            source_asset_kind=kind,
            source_asset_id=asset_id,
            target_asset_key=target,
            batch_context=without_mappings,
        ), (kind, asset_id)


def _seed_budget_assets(
    db_session: Session, project: Project, *, count: int, offset: int = 0
) -> None:
    for index in range(offset, offset + count):
        table = _table(db_session, project, f"budget_table_{index}")
        _mapping(db_session, table)
        _document(db_session, project, f"budget doc {index}")
    db_session.commit()


def test_completeness_query_budget_is_bounded_and_flat(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    db_session: Session,
    engine: Engine,
    project: Project,
) -> None:
    """The endpoint must stay <= 20 statements and not grow with asset count."""

    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            strategy=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
        )
    )
    _seed_budget_assets(db_session, project, count=4)

    url = f"/api/admin/ontology/completeness?project_id={project.id}"
    # Warm up before each measured request so both measurements capture the
    # steady-state request (the seed commits expire the test session's
    # identity map, which would otherwise add refresh statements to one run).
    warmup = admin_client.get(url)
    assert warmup.status_code == 200, warmup.text

    with _statement_capture(engine) as first_statements:
        first = admin_client.get(url)
    assert first.status_code == 200, first.text
    assert first.json()["summary"]["total_assets"] == 8

    _seed_budget_assets(db_session, project, count=4, offset=4)
    warmup = admin_client.get(url)
    assert warmup.status_code == 200, warmup.text

    with _statement_capture(engine) as second_statements:
        second = admin_client.get(url)
    assert second.status_code == 200, second.text
    assert second.json()["summary"]["total_assets"] == 16

    assert len(first_statements) <= 20, "\n\n".join(first_statements)
    assert len(second_statements) == len(first_statements), (
        "statement count must stay flat when assets double: "
        f"{len(first_statements)} -> {len(second_statements)}"
    )


def test_latest_projection_runs_distinct_on_matches_python_dedupe(
    db_session: Session,
    project: Project,
) -> None:
    """Selection rule: newest locator-less run wins; else newest run."""

    locator_then_null = _table(db_session, project, "locator_then_null")
    only_locators = _table(db_session, project, "only_locators")
    null_newest = _table(db_session, project, "null_newest")
    base = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    def _run(table: DataTable, *, minutes: int, locator: dict | None) -> OntologyProjectionRun:
        run = OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            trigger_kind="manual",
            projector_id="tabular_projector",
            write_scope=f"table:{table.id}",
            status="completed",
            source_locator=locator,
            started_at=base + timedelta(minutes=minutes),
            completed_at=base + timedelta(minutes=minutes),
        )
        db_session.add(run)
        return run

    # Newest run is locator-scoped; an older locator-less run must win.
    expected_locator_then_null = _run(locator_then_null, minutes=1, locator=None)
    _run(locator_then_null, minutes=2, locator={"row_key": "r1"})
    _run(locator_then_null, minutes=0, locator=None)
    # Every run is locator-scoped; the newest one must win.
    _run(only_locators, minutes=1, locator={"row_key": "r1"})
    expected_only_locators = _run(only_locators, minutes=3, locator={"row_key": "r2"})
    # Newest run is already locator-less; it must win untouched.
    expected_null_newest = _run(null_newest, minutes=5, locator=None)
    _run(null_newest, minutes=4, locator={"row_key": "r9"})
    db_session.commit()

    latest = _latest_projection_runs(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        asset_refs=[
            ("datatable", locator_then_null.id),
            ("datatable", only_locators.id),
            ("datatable", null_newest.id),
        ],
    )

    assert latest[("datatable", locator_then_null.id)].id == expected_locator_then_null.id
    assert latest[("datatable", only_locators.id)].id == expected_only_locators.id
    assert latest[("datatable", null_newest.id)].id == expected_null_newest.id


def test_latest_runs_distinct_on_matches_python_dedupe(
    db_session: Session,
    project: Project,
) -> None:
    table = _table(db_session, project, "runs_dedupe")
    mapping = _mapping(db_session, table)
    base = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    def _run(*, minutes: int, status: str) -> TabularOntologyMaterializationRun:
        run = TabularOntologyMaterializationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            schema_fingerprint=schema_fingerprint(table),
            status=status,
            started_at=base + timedelta(minutes=minutes),
            completed_at=base + timedelta(minutes=minutes),
            row_count=1,
            entity_count=1,
            relationship_count=0,
            failed_row_count=0,
        )
        db_session.add(run)
        return run

    _run(minutes=0, status="completed")
    expected_success = _run(minutes=1, status="completed_with_errors")
    expected_any = _run(minutes=2, status="failed")
    db_session.commit()

    latest_any, latest_success = _latest_runs(db_session, mapping_ids=[mapping.id])

    assert latest_any[mapping.id].id == expected_any.id
    assert latest_success[mapping.id].id == expected_success.id


def test_latest_profiles_distinct_on_picks_newest(
    db_session: Session,
    project: Project,
) -> None:
    table = _table(db_session, project, "profiles_dedupe")
    base = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)

    def _profile(*, minutes: int, fingerprint: str) -> TabularOntologyProfile:
        profile = TabularOntologyProfile(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            schema_fingerprint=schema_fingerprint(table),
            profile_fingerprint=fingerprint,
            row_count=1,
            captured_at=base + timedelta(minutes=minutes),
        )
        db_session.add(profile)
        return profile

    _profile(minutes=0, fingerprint="old")
    expected = _profile(minutes=2, fingerprint="new")
    _profile(minutes=1, fingerprint="middle")
    db_session.commit()

    latest = _latest_profiles(db_session, table_ids=[table.id])

    assert latest[table.id].id == expected.id
    assert latest[table.id].profile_fingerprint == "new"


def _contract_policy_for(client: TestClient, project: Project, asset_id: uuid.UUID) -> dict:
    response = client.get(f"/api/admin/ontology/completeness?project_id={project.id}")
    assert response.status_code == 200, response.text
    row = next(row for row in response.json()["assets"] if row["asset_id"] == str(asset_id))
    return row["contract_policy"]


def test_completeness_contract_policy_for_table_without_policy_row_is_unrestricted(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = _table(db_session, project, "unpolicied")
    _mapping(db_session, table)

    policy = _contract_policy_for(admin_client, project, table.id)

    assert policy == {
        "policy_id": None,
        "inherited": False,
        "entity_type_scope": "unbounded",
        "relationship_type_scope": "unbounded",
        "allowed_entity_types": [],
        "allowed_relationship_types": [],
        "tabular_entity_projection_mode": "mapping",
    }


def test_completeness_contract_policy_reports_inherited_project_row(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = _table(db_session, project, "inherits_project_policy")
    _mapping(db_session, table)
    project_row = OntologyProjectionPolicy(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="datatable",
        source_asset_id=None,
        target_asset_key="tabular_ontology",
        mode="terminal_only",
        metadata_json={
            "ontology_contract_mode": "entities_only",
            "entity_type_scope": "selected",
            "allowed_entity_types": ["thing"],
            "relationship_type_scope": "unbounded",
        },
    )
    db_session.add(project_row)
    db_session.commit()

    policy = _contract_policy_for(admin_client, project, table.id)

    assert policy["policy_id"] == str(project_row.id)
    assert policy["inherited"] is True
    assert policy["entity_type_scope"] == "selected"
    assert policy["allowed_entity_types"] == ["thing"]
    assert policy["relationship_type_scope"] == "unbounded"


def test_completeness_contract_policy_prefers_the_assets_own_row(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project, "Own policy")
    for source_asset_id, scope in ((None, "unbounded"), (document.id, "selected")):
        db_session.add(
            OntologyProjectionPolicy(
                tenant_id=project.tenant_id,
                project_id=project.id,
                source_asset_kind="document",
                source_asset_id=source_asset_id,
                target_asset_key="entities",
                mode="immediate",
                metadata_json={
                    "ontology_contract_mode": "entities_only",
                    "entity_type_scope": scope,
                    "allowed_entity_types": ["thing"] if scope == "selected" else [],
                },
            )
        )
    db_session.commit()

    policy = _contract_policy_for(admin_client, project, document.id)

    assert policy["inherited"] is False
    assert policy["entity_type_scope"] == "selected"
    assert policy["allowed_entity_types"] == ["thing"]
    assert policy["tabular_entity_projection_mode"] == "mapping"


def test_completeness_rows_carry_asset_tags_and_full_note(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = _table(db_session, project, "tagged_source")
    document = _document(db_session, project, "Tagged memo")
    bare = _table(db_session, project, "bare_source")
    long_note = "Raw roster tab. Feeds Acme shared sheets - entities.\n" + ("x" * 5000)

    def tag(kind: AssetKind, asset_id: uuid.UUID, label: str, color: str | None = None) -> None:
        body = {"asset_kind": kind.value, "asset_id": str(asset_id), "label": label}
        if color is not None:
            body["color"] = color
        response = admin_client.post(f"/api/projects/{project.id}/tags", json=body)
        assert response.status_code == 201, response.text

    def note(kind: AssetKind, asset_id: uuid.UUID, text: str) -> None:
        response = admin_client.put(
            f"/api/projects/{project.id}/notes",
            json={"asset_kind": kind.value, "asset_id": str(asset_id), "body": text},
        )
        assert response.status_code == 200, response.text

    tag(AssetKind.DATATABLE, table.id, "feeds transform", "#2563eb")
    tag(AssetKind.DATATABLE, table.id, "client data")
    tag(AssetKind.DOCUMENT, document.id, "ontology", "#16a34a")
    note(AssetKind.DATATABLE, table.id, long_note)
    note(AssetKind.DOCUMENT, document.id, "   ")

    response = admin_client.get(f"/api/admin/ontology/completeness?project_id={project.id}")
    assert response.status_code == 200, response.text
    rows = {row["asset_id"]: row for row in response.json()["assets"]}

    assert rows[str(table.id)]["tags"] == [
        {"label": "client data", "color": None},
        {"label": "feeds transform", "color": "#2563eb"},
    ]
    assert rows[str(table.id)]["note"] == long_note
    assert rows[str(document.id)]["tags"] == [{"label": "ontology", "color": "#16a34a"}]
    assert rows[str(document.id)]["note"] is None
    assert rows[str(bare.id)]["tags"] == []
    assert rows[str(bare.id)]["note"] is None


def test_completeness_applies_project_metadata_export_controls(
    monkeypatch: pytest.MonkeyPatch,
    admin_client: TestClient,
    project: Project,
) -> None:
    from fastapi import HTTPException

    from backend.api.deps import ProjectPolicyOperation

    calls: list[object] = []

    def refuse(_session, project_id, _user, *, operation, **_kwargs) -> None:
        calls.append((project_id, operation))
        raise HTTPException(status_code=403, detail="Export controls block this read")

    monkeypatch.setattr(
        "backend.api.admin_ontology.completeness.routes.verify_project_export_controls",
        refuse,
    )
    response = admin_client.get(f"/api/admin/ontology/completeness?project_id={project.id}")

    assert response.status_code == 403, response.text
    assert calls == [(project.id, ProjectPolicyOperation.ASSET_READ_METADATA)]


def test_failed_mapping_reports_its_runs_error_until_a_later_success(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    table = _table(db_session, project, "erroring_source")
    tx = _commit(db_session, table, [1], "erroring-seed")
    mapping = _mapping(db_session, table)
    error = (
        "(psycopg2.errors.LockNotAvailable) canceling statement due to lock timeout\n"
        'CONTEXT:  SQL function "table_storage_lock" statement 1\n' + ("detail " * 300)
    )
    now = datetime.now(timezone.utc)

    def run(status: str, minutes: int, run_error: str | None) -> None:
        db_session.add(
            TabularOntologyMaterializationRun(
                tenant_id=table.tenant_id,
                project_id=table.project_id,
                datatable_id=table.id,
                mapping_id=mapping.id,
                source_transaction_id=tx,
                schema_fingerprint=schema_fingerprint(table),
                status=status,
                started_at=now + timedelta(minutes=minutes),
                completed_at=now + timedelta(minutes=minutes),
                error=run_error,
            )
        )
        db_session.commit()

    def mapping_row() -> dict:
        response = admin_client.get(f"/api/admin/ontology/completeness?project_id={project.id}")
        assert response.status_code == 200, response.text
        row = next(r for r in response.json()["assets"] if r["asset_id"] == str(table.id))
        return row["mappings"][0]

    run("completed", 0, None)
    run("failed", 1, error)
    failed = mapping_row()
    assert failed["status"] == "failed"
    # The run keeps its raw error. People are shown what it means.
    assert failed["latest_error"] == public_errors.BUSY

    run("completed", 2, None)
    assert mapping_row()["latest_error"] is None


def test_a_live_pipeline_cursor_at_the_live_transaction_counts_as_up_to_date(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    from backend.models.tables.read_cursors import (
        CONSUMER_OBSERVATION_MAPPING,
        DataTableReadCursor,
    )

    table = _table(db_session, project, "pipeline_applied")
    built_tx = _commit(db_session, table, [1], "pipeline-built")
    mapping = _mapping(db_session, table)
    now = datetime.now(timezone.utc)
    db_session.add(
        TabularOntologyMaterializationRun(
            tenant_id=table.tenant_id,
            project_id=table.project_id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            source_transaction_id=built_tx,
            schema_fingerprint=schema_fingerprint(table),
            status="completed",
            started_at=now,
            completed_at=now,
        )
    )
    db_session.commit()
    # A newer snapshot the full build never read.
    live_tx = _commit(db_session, table, [1, 2], "pipeline-window")
    cursor = DataTableReadCursor(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        consumer_kind=CONSUMER_OBSERVATION_MAPPING,
        consumer_id=mapping.id,
        datatable_id=table.id,
        transaction_id=built_tx,
    )
    db_session.add(cursor)
    db_session.commit()

    def status() -> tuple[str, str]:
        response = admin_client.get(f"/api/admin/ontology/completeness?project_id={project.id}")
        assert response.status_code == 200, response.text
        row = next(r for r in response.json()["assets"] if r["asset_id"] == str(table.id))
        return row["mappings"][0]["status"], row["mappings"][0]["reason"]

    # The pipeline has not read the newest window yet: genuinely behind.
    assert status()[0] == "stale"

    # The pipeline's mapping step applied every row up to the live snapshot.
    cursor.transaction_id = live_tx
    db_session.add(cursor)
    db_session.commit()
    assert status() == (
        "up_to_date",
        "The pipeline applied every row up to the table's live data.",
    )

    # The cursor only answers "has the live data been read"; a mapping
    # re-approved after its last full build is still stale.
    mapping.approved_at = now + timedelta(hours=1)
    db_session.add(mapping)
    db_session.commit()
    assert status() == (
        "stale",
        "Mapping was approved after the latest successful materialization.",
    )
