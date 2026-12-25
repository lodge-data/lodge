"""Tests for the SpreadsheetWorkspace agent tools.

Exercises spreadsheet query tool actions
list / read / read_state, control tool actions write_cells /
materialize. Each test pins one behaviour the agent loop relies
on so a refactor that breaks the contract surfaces here.
"""

from __future__ import annotations

import asyncio
import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.agent.spreadsheet import (
    ControlSpreadsheetWorkspaceTool,
    QuerySpreadsheetWorkspaceTool,
)
from backend.core.auth.base import AuthUser
from backend.core.spreadsheets.workbook import (
    DEFAULT_WORKSHEET_COLUMN_COUNT,
    DEFAULT_WORKSHEET_ROW_COUNT,
)
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import SpreadsheetWorkspace

pytestmark = pytest.mark.integration


def _session_factory(db_session):
    """Hand the tool a session factory that yields the
    test-fixture session so the tool's session.add / commit /
    refresh land in the same savepoint the test rolls back."""

    class _Ctx:
        def __enter__(self):
            return db_session

        def __exit__(self, *exc) -> None:
            return None

    def _make():
        return _Ctx()

    return _make


def _bound_workspace(
    db_session: Session,
    project: Project,
    workbook: dict,
    rows: pd.DataFrame,
) -> tuple[SpreadsheetWorkspace, DataTable]:
    dt = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="bound_for_agent_tools",
        df=rows,
        source_filename="seed.csv",
    )
    ws = SpreadsheetWorkspace(
        project_id=project.id,
        name="Bound",
        data_source_kind="datatable",
        data_source_id=dt.id,
        seeded_transaction_id=dt.live_transaction_id,
        state_json=workbook,
    )
    db_session.add(ws)
    db_session.commit()
    return ws, dt


def _run(coro):
    """Run an async coroutine to completion. ``asyncio.run`` opens a
    fresh loop per call, which keeps these sync test cases insulated
    from any loop the fixtures may have left behind."""
    return asyncio.run(coro)


def _auth_user(project: Project) -> AuthUser:
    return AuthUser(
        user_id=str(project.owner_id),
        email="spreadsheet-agent-test@example.com",
        display_name="Spreadsheet agent test",
        is_admin=True,
        tenant_id=project.tenant_id,
    )


class TestControlSpreadsheetTool:
    def test_server_backed_view_rejects_workbook_mutation_and_materialize(
        self, db_session: Session, project: Project
    ) -> None:
        ws, _ = _bound_workspace(
            db_session,
            project,
            {
                "custom": {
                    "lodge": {
                        "view_mode": "server_backed",
                        "data_table_id": str(uuid.uuid4()),
                    }
                }
            },
            pd.DataFrame({"value": [1, 2, 3]}),
        )
        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )

        write = _run(
            tool.execute(
                {
                    "action": "write_cells",
                    "workspace_id": str(ws.id),
                    "patch": {"sheet1": {"1": {"0": {"v": "changed"}}}},
                }
            )
        )
        materialize = _run(tool.execute({"action": "materialize", "workspace_id": str(ws.id)}))

        assert "read-only" in write["error"].lower()
        assert "read-only" in materialize["error"].lower()

    def test_write_cells_merges_patch(self, db_session: Session, project: Project) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Editable",
            data_source_kind="blank",
            state_json={
                "sheets": {
                    "s1": {
                        "id": "s1",
                        "cellData": {"0": {"0": {"v": "name"}, "1": {"v": "age"}}},
                    }
                }
            },
        )
        db_session.add(ws)
        db_session.commit()

        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(
            tool.execute(
                {
                    "action": "write_cells",
                    "workspace_id": str(ws.id),
                    "patch": {"s1": {"1": {"0": {"v": "alice"}, "1": {"v": 30}}}},
                }
            )
        )
        assert result["applied_sheets"] == ["s1"]

        db_session.refresh(ws)
        cells = ws.state_json["sheets"]["s1"]["cellData"]
        # Header row preserved; data row added.
        assert cells["0"]["0"]["v"] == "name"
        assert cells["1"]["0"]["v"] == "alice"
        assert cells["1"]["1"]["v"] == 30
        sheet = ws.state_json["sheets"]["s1"]
        assert sheet["rowCount"] == DEFAULT_WORKSHEET_ROW_COUNT
        assert sheet["columnCount"] == DEFAULT_WORKSHEET_COLUMN_COUNT

    def test_write_cells_rejects_columns_beyond_excel_limit(
        self, db_session: Session, project: Project
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Editable",
            data_source_kind="blank",
            state_json={"sheets": {"s1": {"id": "s1", "cellData": {}}}},
        )
        db_session.add(ws)
        db_session.commit()
        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(
            tool.execute(
                {
                    "action": "write_cells",
                    "workspace_id": str(ws.id),
                    "patch": {
                        "s1": {
                            "0": {
                                str(DEFAULT_WORKSHEET_COLUMN_COUNT): {
                                    "v": "too far",
                                },
                            }
                        }
                    },
                }
            )
        )
        assert "error" in result
        assert "limit" in result["error"].lower()

    def test_write_cells_rejects_rows_beyond_excel_limit(
        self, db_session: Session, project: Project
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Editable",
            data_source_kind="blank",
            state_json={"sheets": {"s1": {"id": "s1", "cellData": {}}}},
        )
        db_session.add(ws)
        db_session.commit()
        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(
            tool.execute(
                {
                    "action": "write_cells",
                    "workspace_id": str(ws.id),
                    "patch": {
                        "s1": {
                            str(DEFAULT_WORKSHEET_ROW_COUNT): {
                                "0": {"v": "too far"},
                            }
                        }
                    },
                }
            )
        )
        assert "error" in result
        assert "limit" in result["error"].lower()

    def test_materialize_writes_transaction(self, db_session: Session, project: Project) -> None:
        from backend.core.tables.duckdb import read_datatable_rows

        df_seed = pd.DataFrame({"label": ["a"], "value": [1]})
        workbook = {
            "id": "wb",
            "sheetOrder": ["s1"],
            "sheets": {
                "s1": {
                    "id": "s1",
                    "cellData": {
                        "0": {"0": {"v": "label"}, "1": {"v": "value"}},
                        "1": {"0": {"v": "a"}, "1": {"v": 99}},
                        "2": {"0": {"v": "b"}, "1": {"v": 100}},
                    },
                }
            },
        }
        ws, dt = _bound_workspace(db_session, project, workbook, df_seed)

        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(tool.execute({"action": "materialize", "workspace_id": str(ws.id)}))
        assert "error" not in result, result
        assert result["row_count"] == 2
        assert result["transaction_id"] is not None

        # Verify the bound DataTable's transaction advanced AND
        # the rows match the workbook edits.
        db_session.expire_all()
        dt = db_session.get(DataTable, dt.id)
        rows = read_datatable_rows(db_session, dt).rows
        by_label = {r["label"]: r["value"] for r in rows}
        assert by_label == {"a": 99, "b": 100}

    def test_materialize_blank_workspace_rejected(
        self, db_session: Session, project: Project
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Blank",
            data_source_kind="blank",
            state_json={},
        )
        db_session.add(ws)
        db_session.commit()
        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(tool.execute({"action": "materialize", "workspace_id": str(ws.id)}))
        assert "error" in result
        assert "bound" in result["error"].lower()

    def test_unknown_action_returns_error(self, db_session: Session, project: Project) -> None:
        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(tool.execute({"action": "drop_table", "workspace_id": str(uuid.uuid4())}))
        assert "error" in result

    def test_write_cells_rejects_unknown_sheet(self, db_session: Session, project: Project) -> None:
        # Patch against a sheet that doesn't exist must surface as an
        # error — silently materializing a phantom sheet would corrupt
        # sheetOrder-driven materialize.
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Editable",
            data_source_kind="blank",
            state_json={"sheets": {"s1": {"id": "s1", "cellData": {}}}},
        )
        db_session.add(ws)
        db_session.commit()
        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(
            tool.execute(
                {
                    "action": "write_cells",
                    "workspace_id": str(ws.id),
                    "patch": {"phantom": {"0": {"0": {"v": "x"}}}},
                }
            )
        )
        assert "error" in result
        assert "phantom" in result["error"]

    def test_write_cells_rejects_nested_value(self, db_session: Session, project: Project) -> None:
        # Cell ``v`` must be a scalar — nested objects are rejected
        # at write time so the JSONB blob stays well-shaped.
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Editable",
            data_source_kind="blank",
            state_json={"sheets": {"s1": {"id": "s1", "cellData": {}}}},
        )
        db_session.add(ws)
        db_session.commit()
        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(
            tool.execute(
                {
                    "action": "write_cells",
                    "workspace_id": str(ws.id),
                    "patch": {"s1": {"0": {"0": {"v": {"nested": "object"}}}}},
                }
            )
        )
        assert "error" in result
        assert "scalar" in result["error"].lower()

    def test_write_cells_rejects_oversized_patch(
        self, db_session: Session, project: Project
    ) -> None:
        # Above the row cap; tool should reject before merging so a
        # hostile LLM call can't OOM the worker by allocating a huge
        # cellData dict.
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Editable",
            data_source_kind="blank",
            state_json={"sheets": {"s1": {"id": "s1", "cellData": {}}}},
        )
        db_session.add(ws)
        db_session.commit()
        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        oversized_rows = {str(i): {"0": {"v": f"row{i}"}} for i in range(10_001)}
        result = _run(
            tool.execute(
                {
                    "action": "write_cells",
                    "workspace_id": str(ws.id),
                    "patch": {"s1": oversized_rows},
                }
            )
        )
        assert "error" in result
        assert "too many rows" in result["error"]

    def test_cross_project_workspace_returns_error(
        self, db_session: Session, project: Project, admin_user
    ) -> None:
        # A tool scoped to project A must not act on a workspace
        # belonging to project B even if the agent supplies B's
        # workspace id verbatim.
        from backend.models.projects.projects import Project as ProjectModel

        other = ProjectModel(
            id=uuid.uuid4(),
            name="Other",
            description="cross-project isolation test",
            owner_id=admin_user.id,
        )
        db_session.add(other)
        db_session.commit()
        ws = SpreadsheetWorkspace(
            project_id=other.id,
            name="OtherSheet",
            data_source_kind="blank",
            state_json={"sheets": {"s1": {"id": "s1", "cellData": {}}}},
        )
        db_session.add(ws)
        db_session.commit()
        tool = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(
            tool.execute(
                {
                    "action": "write_cells",
                    "workspace_id": str(ws.id),
                    "patch": {"s1": {"0": {"0": {"v": "x"}}}},
                }
            )
        )
        assert "error" in result
        assert "not found" in result["error"]


class TestQuerySpreadsheetToolListFilters:
    def test_list_excludes_archived_workspaces(self, db_session: Session, project: Project) -> None:
        # Mirror the HTTP GET default — archived workspaces should
        # not surface in the agent's list view, otherwise the agent
        # could pick an archived row and fail later in materialize.
        from datetime import datetime, timezone

        active = SpreadsheetWorkspace(
            project_id=project.id,
            name="Active",
            data_source_kind="blank",
            state_json={},
        )
        archived = SpreadsheetWorkspace(
            project_id=project.id,
            name="Archived",
            data_source_kind="blank",
            state_json={},
            archived_at=datetime.now(timezone.utc),
        )
        db_session.add_all([active, archived])
        db_session.commit()
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        # ``execute`` runs this same query in a reader process with its own
        # database session, which cannot see this test's transaction.
        result = tool._execute_sync({"action": "list"})
        ids = {r["id"] for r in result["rows"]}
        assert str(active.id) in ids
        assert str(archived.id) not in ids
