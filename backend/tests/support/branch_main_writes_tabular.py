"""Branch write cases for tabular mappings, spreadsheet and app workspaces."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import pytest
from sqlmodel import Session, select

import backend.modules.ontology.projection.materialization_run_kind as run_kind
from backend.config import settings
from backend.models.access.users import User
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.service import create_app_workspace
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.support.branch_main_writes import BranchWriteCase, main_row

_SHEET_STATE = {
    "sheetOrder": ["sheet1"],
    "sheets": {"sheet1": {"id": "sheet1", "name": "Sheet1", "cellData": {}}},
}


def _native_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "iceberg_enabled", False)
    monkeypatch.setattr(settings, "new_table_storage_format", "native")


def _native_tables_without_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:

    _native_tables(monkeypatch)
    monkeypatch.setattr(run_kind, "dispatch_materialization_run", lambda **_: None)


def _seed_tabular(session: Session, project: Project, user: User) -> dict[str, Any]:
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    session.add(EntityTypeDefinition(**scoped, name="coin", display_name="Coin"))
    table = ingest(
        session,
        project,
        pd.DataFrame({"coin_id": ["btc", "eth"], "name": ["Bitcoin", "Ether"]}),
        f"coins_{uuid.uuid4().hex[:6]}",
    )
    mapping = TabularOntologyMapping(
        **scoped,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Coins",
        schema_fingerprint="fixture",
        mapping_config={"entity_type": "coin"},
    )
    session.add(mapping)
    session.flush()
    queued_run = TabularOntologyMaterializationRun(
        **scoped,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        status="queued",
        started_at=datetime.now(timezone.utc),
    )
    sheet = SpreadsheetWorkspace(**scoped, name="Budget", state_json=dict(_SHEET_STATE))
    bound_sheet = SpreadsheetWorkspace(
        **scoped,
        name="Coins sheet",
        state_json=dict(_SHEET_STATE),
        data_source_kind="datatable",
        data_source_id=table.id,
        seeded_transaction_id=table.live_transaction_id,
    )
    session.add_all([queued_run, sheet, bound_sheet])
    app = create_app_workspace(
        session, project_id=project.id, tenant_id=project.tenant_id, actor_id=user.id, name="Ops"
    )
    session.commit()
    session.refresh(table)
    return {
        "project": project,
        "table": table,
        "table_transaction_id": table.live_transaction_id,
        "mapping": mapping,
        "queued_run": queued_run,
        "sheet": sheet,
        "bound_sheet": bound_sheet,
        "app": app,
    }


def _table_profile_request(context: dict[str, Any], _attempt: int):
    return ("POST", f"/api/tables/{context['table'].id}/ontology/profile", None)


def _mapping_create_request(context: dict[str, Any], attempt: int):
    return (
        "POST",
        f"/api/projects/{context['project'].id}/ontology/tabular/mappings",
        {
            "datatable_id": str(context["table"].id),
            "mapping_config": {
                "entity_type": "coin",
                "aggregation": "row_per_entity",
                "identity_columns": ["coin_id"],
                "name_column": "name",
                "property_mappings": [
                    {"column": "name", "property": f"label_v{attempt}", "type": "string"}
                ],
            },
        },
    )


def _materialize_request(context: dict[str, Any], _attempt: int):
    return ("POST", f"/api/ontology/tabular/mappings/{context['mapping'].id}/materialize", {})


def _tabular_unchanged(session: Session, context: dict[str, Any]) -> None:
    table = main_row(session, DataTable, context["table"].id)
    assert table.live_transaction_id == context["table_transaction_id"]
    mappings = session.exec(
        select(TabularOntologyMapping)
        .where(TabularOntologyMapping.project_id == context["project"].id)
        .where(TabularOntologyMapping.project_branch_id.is_(None))  # type: ignore[union-attr]
        .execution_options(include_all_project_branches=True)
    ).all()
    assert [(row.id, row.status) for row in mappings] == [(context["mapping"].id, "active")]
    runs = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(TabularOntologyMaterializationRun.project_id == context["project"].id)
        .where(TabularOntologyMaterializationRun.project_branch_id.is_(None))  # type: ignore[union-attr]
        .execution_options(include_all_project_branches=True)
    ).all()
    assert [(row.id, row.status) for row in runs] == [(context["queued_run"].id, "queued")]


def _run_cancel_request(context: dict[str, Any], _attempt: int):
    return (
        "POST",
        f"/api/ontology/tabular/materialization-runs/{context['queued_run'].id}/cancel",
        None,
    )


def _sheet_patch_request(context: dict[str, Any], attempt: int):
    return ("PATCH", f"/api/spreadsheet-workspaces/{context['sheet'].id}", {"name": f"v{attempt}"})


def _sheet_action_request(context: dict[str, Any], attempt: int):
    return (
        "POST",
        f"/api/spreadsheet-workspaces/{context['sheet'].id}/actions",
        {
            "action": "write_range",
            "sheet_id": "sheet1",
            "range": "A1:B2",
            "values": [["Ticker", "Close"], ["BTC", 65000 + attempt]],
        },
    )


def _sheets_unchanged(session: Session, context: dict[str, Any]) -> None:
    for key in ("sheet", "bound_sheet"):
        row = main_row(session, SpreadsheetWorkspace, context[key].id)
        assert row.name == context[key].name
        assert row.state_json == _SHEET_STATE
    _tabular_unchanged(session, context)


def _sheet_reseed_request(context: dict[str, Any], _attempt: int):
    return ("POST", f"/api/spreadsheet-workspaces/{context['bound_sheet'].id}/reseed", None)


def _sheet_materialize_request(context: dict[str, Any], attempt: int):
    cells = {
        "0": {"0": {"v": "coin_id"}, "1": {"v": "name"}},
        "1": {"0": {"v": "sol"}, "1": {"v": f"Solana v{attempt}"}},
    }
    state = {
        "sheetOrder": ["sheet1"],
        "sheets": {"sheet1": {"id": "sheet1", "name": "Sheet1", "cellData": cells}},
    }
    return (
        "POST",
        f"/api/spreadsheet-workspaces/{context['bound_sheet'].id}/materialize",
        {"state_json": state},
    )


def _app_patch_request(context: dict[str, Any], attempt: int):
    return ("PATCH", f"/api/app-workspaces/{context['app'].id}", {"name": f"Ops v{attempt}"})


def _app_unchanged(session: Session, context: dict[str, Any]) -> None:
    assert main_row(session, AppWorkspace, context["app"].id).name == "Ops"


TABULAR_CASES: list[BranchWriteCase] = [
    BranchWriteCase(
        route="POST /api/tables/{table_id}/ontology/profile",
        seed=_seed_tabular,
        request=_table_profile_request,
        verify_main=_tabular_unchanged,
        prepare=_native_tables,
    ),
    BranchWriteCase(
        route="POST /api/projects/{project_id}/ontology/tabular/mappings",
        seed=_seed_tabular,
        request=_mapping_create_request,
        verify_main=_tabular_unchanged,
        prepare=_native_tables,
    ),
    BranchWriteCase(
        route="POST /api/ontology/tabular/mappings/{mapping_id}/materialize",
        seed=_seed_tabular,
        request=_materialize_request,
        verify_main=_tabular_unchanged,
        prepare=_native_tables_without_dispatch,
    ),
    BranchWriteCase(
        route="POST /api/ontology/tabular/materialization-runs/{run_id}/cancel",
        seed=_seed_tabular,
        request=_run_cancel_request,
        verify_main=_tabular_unchanged,
        prepare=_native_tables,
        main_only_status=409,
    ),
    BranchWriteCase(
        route="PATCH /api/spreadsheet-workspaces/{workspace_id}",
        seed=_seed_tabular,
        request=_sheet_patch_request,
        verify_main=_sheets_unchanged,
        prepare=_native_tables,
    ),
    BranchWriteCase(
        route="POST /api/spreadsheet-workspaces/{workspace_id}/actions",
        seed=_seed_tabular,
        request=_sheet_action_request,
        verify_main=_sheets_unchanged,
        prepare=_native_tables,
    ),
    BranchWriteCase(
        route="POST /api/spreadsheet-workspaces/{workspace_id}/reseed",
        seed=_seed_tabular,
        request=_sheet_reseed_request,
        verify_main=_sheets_unchanged,
        prepare=_native_tables,
    ),
    BranchWriteCase(
        route="POST /api/spreadsheet-workspaces/{workspace_id}/materialize",
        seed=_seed_tabular,
        request=_sheet_materialize_request,
        verify_main=_sheets_unchanged,
        prepare=_native_tables,
    ),
    BranchWriteCase(
        route="PATCH /api/app-workspaces/{workspace_id}",
        seed=_seed_tabular,
        request=_app_patch_request,
        verify_main=_app_unchanged,
        prepare=_native_tables,
    ),
]
