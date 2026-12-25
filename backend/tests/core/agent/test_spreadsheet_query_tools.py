"""Permission and data reads through the spreadsheet query tool."""

import json
import uuid

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.core.agent.spreadsheet import (
    ControlSpreadsheetWorkspaceTool,
    QuerySpreadsheetWorkspaceTool,
)
from backend.core.agent.spreadsheet.query_tools import _list_cursor_cipher
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.permissions import add_member
from backend.tests.core.agent.test_spreadsheet_tools import _auth_user, _run, _session_factory
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_operation,
    restrict_record,
)
from backend.tests.support.isolated_reader_fixtures import (
    db_session as db_session,
)
from backend.tests.support.isolated_reader_fixtures import (
    engine as engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    owner_engine as owner_engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_redis as reader_redis,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("reader_redis")]


class TestQuerySpreadsheetTool:
    def test_list_cursor_does_not_expose_agent_restricted_workbooks(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        normal_user.tenant_id = project.tenant_id
        db_session.add(normal_user)
        add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
        base = uuid.uuid4().int & ~0xFF
        hidden = SpreadsheetWorkspace(
            id=uuid.UUID(int=base + 1), project_id=project.id, name="Hidden"
        )
        visible = SpreadsheetWorkspace(
            id=uuid.UUID(int=base + 2), project_id=project.id, name="Visible"
        )
        db_session.add_all([hidden, visible])
        db_session.flush()
        hidden_id, visible_id = str(hidden.id), str(visible.id)
        defined = define_dimension(db_session, project, "team", ["staff"])
        restrict_operation(
            db_session, defined, "spreadsheet_workspace", hidden.id, "agent", "staff"
        )
        db_session.commit()
        caller = AuthUser(
            user_id=str(normal_user.id),
            email=normal_user.email,
            display_name=normal_user.display_name,
            tenant_id=project.tenant_id,
        )
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=caller
        )
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", caller.user_id)),
        ):
            first = _run(tool.execute({"action": "list", "limit": 1}))
            assert [row["id"] for row in first["rows"]] == [visible_id]
            assert first["has_more"] is False
            assert first["next_cursor"] is None
            assert hidden_id not in str(first)

    def test_list_pages_metadata_without_loading_workbook_contents(
        self, db_session: Session, project: Project
    ) -> None:
        rows = [
            SpreadsheetWorkspace(
                project_id=project.id, name=f"Book {i}", state_json={"large": "x" * 1000}
            )
            for i in range(3)
        ]
        db_session.add_all(rows)
        db_session.flush()
        expected_ids = [str(row.id) for row in rows]
        db_session.commit()
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        statements: list[str] = []

        def observe(_conn, _cursor, statement, _params, _context, _many):
            if "FROM spreadsheet_workspaces" in statement:
                statements.append(statement)

        event.listen(db_session.bind, "before_cursor_execute", observe)
        try:
            # Observe SQL in this process; the public call below runs in a child.
            first = tool._execute_sync({"action": "list", "limit": 2})
            db_session.rollback()
            assert first["has_more"] is True
            assert len(first["rows"]) == 2
            cursor = first["next_cursor"]
            assert cursor and all(identity not in cursor for identity in expected_ids)
            second = _run(tool.execute({"action": "list", "limit": 2, "cursor": cursor}))
            assert second["has_more"] is False
            assert second["next_cursor"] is None
            ids = [row["id"] for row in first["rows"] + second["rows"]]
            assert sorted(ids) == sorted(expected_ids)
            assert all("state_json" not in statement for statement in statements)
            assert statements
            listing_queries = [s for s in statements if "ORDER BY" in s.upper()]
            assert listing_queries and all("LIMIT" in s.upper() for s in listing_queries)
            isolated = _run(tool.execute({"action": "list", "limit": 2}))
            assert [row["id"] for row in isolated["rows"]] == [row["id"] for row in first["rows"]]
            assert "error" in _run(tool.execute({"action": "list", "limit": 21}))
            assert "error" in _run(tool.execute({"action": "list", "cursor": cursor + "broken"}))
            other_scope = (
                _list_cursor_cipher()
                .encrypt(
                    json.dumps(
                        {
                            "purpose": "spreadsheet-list-v1",
                            "project": "other",
                            "user": tool._auth_user.user_id,
                            "last": expected_ids[0],
                        }
                    ).encode()
                )
                .decode()
            )
            assert "error" in _run(tool.execute({"action": "list", "cursor": other_scope}))
            other_user = (
                _list_cursor_cipher()
                .encrypt(
                    json.dumps(
                        {
                            "purpose": "spreadsheet-list-v1",
                            "project": str(project.id),
                            "user": "other",
                            "last": expected_ids[0],
                        }
                    ).encode()
                )
                .decode()
            )
            assert "error" in _run(tool.execute({"action": "list", "cursor": other_user}))
        finally:
            event.remove(db_session.bind, "before_cursor_execute", observe)

    def test_list_keeps_workbooks_deferred_when_recording_read_evidence(
        self, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        workspace = SpreadsheetWorkspace(
            project_id=project.id, name="Book", state_json={"large": "x" * 1000}
        )
        db_session.add(workspace)
        db_session.commit()
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        db_session.expunge_all()
        monkeypatch.setattr("backend.core.agent.pipeline_read_evidence.active", lambda: True)
        monkeypatch.setattr(
            "backend.core.agent.pipeline_read_evidence.record_sources", lambda *a: None
        )
        statements: list[str] = []

        def observe(_conn, _cursor, statement, _params, _context, _many):
            if "FROM spreadsheet_workspaces" in statement:
                statements.append(statement)

        event.listen(db_session.bind, "before_cursor_execute", observe)
        try:
            result = tool._execute_sync({"action": "list"})
            assert len(result["rows"]) == 1
            assert statements and all("state_json" not in statement for statement in statements)
            db_session.rollback()
        finally:
            event.remove(db_session.bind, "before_cursor_execute", observe)

    @pytest.mark.parametrize("restriction", ["read", "agent"])
    def test_restricted_workspace_is_absent_until_the_reader_is_entitled(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
        restriction: str,
    ) -> None:
        normal_user.tenant_id = project.tenant_id
        db_session.add(normal_user)
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        workspace = SpreadsheetWorkspace(
            project_id=project.id,
            name="Staff only",
            data_source_kind="blank",
            state_json={},
        )
        db_session.add(workspace)
        db_session.flush()
        workspace_id = workspace.id
        tenant_id = project.tenant_id
        defined = define_dimension(db_session, project, "team", ["staff"])
        if restriction == "read":
            restrict_record(db_session, defined, "spreadsheet_workspaces", workspace_id, "staff")
        else:
            restrict_operation(
                db_session, defined, "spreadsheet_workspace", workspace_id, "agent", "staff"
            )
        db_session.commit()

        caller = AuthUser(
            user_id=str(normal_user.id),
            email=normal_user.email,
            display_name=normal_user.display_name,
            tenant_id=project.tenant_id,
        )
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session),
            project.id,
            user_id=normal_user.id,
            auth_user=caller,
        )
        read = {"action": "read", "workspace_id": str(workspace_id)}

        reader = AccessPrincipal("user", str(normal_user.id))
        with tenant_scope(tenant_id), principal_scope(reader):
            assert _run(tool.execute({"action": "list"}))["rows"] == []
            assert _run(tool.execute(read)) == {
                "error": f"spreadsheet workspace {workspace_id} not found"
            }

            grant_principal(db_session, defined, reader, "staff")
            db_session.commit()
            listing = _run(tool.execute({"action": "list"}))
            assert [row["id"] for row in listing["rows"]] == [str(workspace_id)]
            assert _run(tool.execute(read))["id"] == str(workspace_id)

    def test_list_returns_project_workspaces(self, db_session: Session, project: Project) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Test",
            data_source_kind="blank",
            state_json={},
        )
        db_session.add(ws)
        db_session.commit()
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session),
            project.id,
            user_id=project.owner_id,
            auth_user=_auth_user(project),
        )
        result = _run(tool.execute({"action": "list"}))
        assert "rows" in result
        assert any(r["id"] == str(ws.id) for r in result["rows"])

    def test_list_emits_columns_alongside_table_render_hint(
        self, db_session: Session, project: Project
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Contract",
            data_source_kind="blank",
            state_json={},
        )
        db_session.add(ws)
        db_session.commit()
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session),
            project.id,
            user_id=project.owner_id,
            auth_user=_auth_user(project),
        )
        result = _run(tool.execute({"action": "list"}))
        assert result["render_hint"] == "table"
        assert isinstance(result["columns"], list) and result["columns"], (
            "table render_hint requires a non-empty columns list"
        )
        row_keys = set(result["rows"][0].keys())
        assert set(result["columns"]).issubset(row_keys), (
            "every declared column must exist on every row"
        )
        assert result["row_count"] == len(result["rows"])

    def test_read_returns_metadata(self, db_session: Session, project: Project) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Inspect me",
            data_source_kind="blank",
            state_json={"sheets": {"s1": {}, "s2": {}}},
        )
        db_session.add(ws)
        db_session.commit()
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session),
            project.id,
            user_id=project.owner_id,
            auth_user=_auth_user(project),
        )
        result = _run(tool.execute({"action": "read", "workspace_id": str(ws.id)}))
        assert result["name"] == "Inspect me"
        assert result["sheet_count"] == 2

    def test_read_state_truncates_preview(self, db_session: Session, project: Project) -> None:
        # 300 rows; preview cap is 200 — expect truncated=True.
        cell_data = {str(i): {"0": {"v": f"row{i}"}} for i in range(300)}
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Big",
            data_source_kind="blank",
            state_json={"sheets": {"s1": {"cellData": cell_data}}},
        )
        db_session.add(ws)
        db_session.commit()
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session),
            project.id,
            user_id=project.owner_id,
            auth_user=_auth_user(project),
        )
        result = _run(tool.execute({"action": "read_state", "workspace_id": str(ws.id)}))
        sheet = result["sheets"][0]
        assert sheet["truncated"] is True
        assert len(sheet["cellData"]) == 200

    def test_complete_ranges_have_used_bounds_and_a_consistent_revision(
        self, db_session: Session, project: Project
    ) -> None:
        state = {
            "sheetOrder": ["s1", "s1"],
            "sheets": {
                "s1": {
                    "name": "Orders",
                    "cellData": {
                        "0": {"0": {"v": "first"}},
                        "250": {"30": {"v": "last"}},
                    },
                }
            },
        }
        ws = SpreadsheetWorkspace(project_id=project.id, name="Orders", state_json=state)
        db_session.add(ws)
        db_session.commit()
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        args = {"workspace_id": str(ws.id)}
        listing = _run(tool.execute({**args, "action": "list_sheets"}))
        assert len(listing["sheets"]) == 1
        assert listing["sheets"][0]["usedRowCount"] == 251
        assert listing["sheets"][0]["usedColumnCount"] == 31
        revision = listing["revision"]
        page = _run(
            tool.execute(
                {
                    **args,
                    "action": "read_range",
                    "sheet_id": "s1",
                    "range": "AE251",
                    "expected_revision": revision,
                }
            )
        )
        assert page["values"] == [["last"]]
        assert page["revision"] == revision
        assert _run(tool.execute({**args, "action": "read"}))["revision"] == revision

        writer = ControlSpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        written = _run(
            writer.execute(
                {
                    **args,
                    "action": "write_cells",
                    "patch": {"s1": {"0": {"0": {"v": "new"}}}},
                }
            )
        )
        assert "error" not in written
        stale = _run(
            tool.execute(
                {
                    **args,
                    "action": "read_range",
                    "sheet_id": "s1",
                    "range": "A1",
                    "expected_revision": revision,
                }
            )
        )
        assert "changed" in stale["error"]
        assert _run(tool.execute({**args, "action": "read"}))["revision"] != revision

    @pytest.mark.parametrize(
        "cell_data",
        [
            {"1048576": {"0": {"v": "outside"}}},
            {"0": {"16384": {"v": "outside"}}},
            {"not-a-row": {"0": {"v": "hidden"}}},
        ],
    )
    def test_complete_read_refuses_cells_normalization_would_drop(
        self, db_session: Session, project: Project, cell_data: dict
    ) -> None:
        ws = SpreadsheetWorkspace(
            project_id=project.id,
            name="Invalid",
            state_json={"sheets": {"s1": {"cellData": cell_data}}},
        )
        db_session.add(ws)
        db_session.commit()
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(tool.execute({"action": "list_sheets", "workspace_id": str(ws.id)}))
        assert "error" in result

    def test_unknown_workspace_returns_error_dict(
        self, db_session: Session, project: Project
    ) -> None:
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(tool.execute({"action": "read", "workspace_id": str(uuid.uuid4())}))
        assert "error" in result

    def test_read_action_requires_workspace_id(self, db_session: Session, project: Project) -> None:
        tool = QuerySpreadsheetWorkspaceTool(
            _session_factory(db_session), project.id, auth_user=_auth_user(project)
        )
        result = _run(tool.execute({"action": "read"}))
        assert "error" in result
        assert "workspace_id" in result["error"]
