"""Tests for the ``run_python`` agent tool.

Pins:

- ``action=run`` executes code in the conversation session and reports
  created files; validation errors come back as ``{"error": ...}``
  instead of raising into the agent loop.
- ``action=stage_query`` exports SELECT results through the injected
  table-query surface into ``inputs/`` as CSV; missing surface and
  query errors are reported, not raised. Each successful export records
  its staged path and row count in the session's data-provenance record
  (read back via ``load_stage_query_exports`` by the managed-pipeline
  artifact coverage gate), without double-counting identical re-exports.
- ``action=deliver_file`` publishes a session file through the governed
  File-asset path with provenance, and refuses jail escapes, missing
  files, empty files, and oversized files.
- ``action=deliver_file`` attaches ``data_provenance_warning`` when every
  ``stage_query`` in the conversation session failed and none succeeded,
  including across tool instances (counts persist in the session workdir),
  and omits it once any query succeeded.
- ``action=inspect_file`` renders a staged source file to page images so
  the agent can see it, and ``from_page`` outranks ``path`` in action
  inference so an inspection is never published as a deliverable.
- ``mutation_kind`` marks only ``deliver_file`` as an asset write.
- A missing or empty ``action`` is inferred from the payload (``code``
  -> ``run``, ``sql`` -> ``stage_query``, ``path`` -> ``deliver_file``);
  with no inferable payload the unknown-action error is kept, and
  ``mutation_kind`` applies the same inference so a defaulted
  ``deliver_file`` still gates as an asset write.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from contextlib import contextmanager
from io import BytesIO

import pytest
from sqlmodel import Session, select

import backend.core.agent.run_python.deliver as run_python_deliver_module
import backend.core.agent.run_python.input_staging as run_python_staging_module
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.run_python.provenance_records import (
    load_stage_query_exports,
    record_document_verified,
)
from backend.core.agent.run_python.session_executor import session_workdir
from backend.core.agent.run_python.tool import RunPythonTool
from backend.models.access.users import User
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.object_storage import get_object_storage

pytestmark = pytest.mark.unit


class _StubTableQuery:
    def __init__(self, result: dict) -> None:
        self.result = result
        self.calls: list[str] = []
        self.max_rows_calls: list[int | None] = []

    def execute_select_only(self, sql: str, *, max_rows: int | None = None) -> dict:
        self.calls.append(sql)
        self.max_rows_calls.append(max_rows)
        return self.result


def _conversation(db_session: Session, project: Project, user: User) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=user.id,
        title="Python session test",
    )
    db_session.add(conversation)
    db_session.flush()
    return conversation


def _tool(
    db_session: Session,
    project: Project,
    user: User,
    conversation: Conversation,
    table_query: _StubTableQuery | None = None,
) -> RunPythonTool:
    @contextmanager
    def session_factory():
        yield db_session

    tool = RunPythonTool(
        session_factory=session_factory,
        conversation_id=conversation.id,
        project_id=project.id,
        user_id=user.id,
        auth_user=None,
        table_query=table_query,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-1",
            turn_index=1,
            user_id=user.id,
        )
    )
    return tool


def _execute(tool: RunPythonTool, tool_input: dict) -> dict:
    return asyncio.run(tool.execute(tool_input))


class TestRunAction:
    def test_run_creates_output_files(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        result = _execute(
            tool,
            {
                "action": "run",
                "code": (
                    "import csv\n"
                    "with open('outputs/summary.csv', 'w', newline='') as f:\n"
                    "    writer = csv.writer(f)\n"
                    "    writer.writerow(['metric', 'value'])\n"
                    "    writer.writerow(['rows', 3])\n"
                    "print('summary written')\n"
                ),
            },
        )

        assert result.get("ok") is True, result
        assert "summary written" in result["stdout"]
        assert "outputs/summary.csv" in [f["path"] for f in result["files_created"]]

    def test_run_reports_validation_error(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        result = _execute(tool, {"action": "run", "code": "import socket\n"})

        assert "imports not allowed" in result["error"]

    def test_unknown_action_reported(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        result = _execute(tool, {"action": "destroy"})

        assert "unknown action" in result["error"]

    def test_mutation_kind_gates_delivery_only(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        assert tool.mutation_kind({"action": "run"}) == "read"
        assert tool.mutation_kind({"action": "list_files"}) == "read"
        assert tool.mutation_kind({"action": "stage_query"}) == "read"
        assert tool.mutation_kind({"action": "deliver_file"}) == "asset_write"


class TestActionDefaulting:
    """Missing/empty action is inferred from the payload field."""

    def test_missing_action_with_code_defaults_to_run(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        result = _execute(tool, {"code": "print('defaulted to run')\n"})

        assert result.get("ok") is True, result
        assert "defaulted to run" in result["stdout"]

    def test_empty_action_with_code_defaults_to_run(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        result = _execute(tool, {"action": "  ", "code": "print('still runs')\n"})

        assert result.get("ok") is True, result
        assert "still runs" in result["stdout"]

    def test_missing_action_with_sql_defaults_to_stage_query(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        stub = _StubTableQuery(
            {
                "rows": [{"study": "alpha"}],
                "columns": [{"name": "study"}],
                "truncated": False,
            }
        )
        tool = _tool(db_session, project, admin_user, conversation, table_query=stub)

        result = _execute(tool, {"sql": "SELECT * FROM trials", "filename": "trials"})

        assert result["staged_path"] == "inputs/trials.csv"
        assert result["row_count"] == 1
        assert stub.calls == ["SELECT * FROM trials"]

    def test_missing_action_with_path_defaults_to_deliver_file(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        workdir = session_workdir(conversation.id)
        (workdir / "outputs" / "report.txt").write_text("inferred delivery")

        result = _execute(tool, {"path": "outputs/report.txt"})

        assert result["render_hint"] == "artifact_materialized"
        assert result["asset"]["filename"] == "report.txt"

    def test_missing_action_without_payload_keeps_error(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        result = _execute(tool, {})

        assert "unknown action" in result["error"]

    def test_mutation_kind_applies_the_same_inference(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        assert tool.mutation_kind({"path": "outputs/report.txt"}) == "asset_write"
        assert tool.mutation_kind({"code": "print(1)\n"}) == "read"
        assert tool.mutation_kind({"sql": "SELECT 1"}) == "read"
        assert tool.mutation_kind({}) == "read"


class TestInspectFile:
    """Dispatch for the read path: looking at a staged source file.

    The action itself is covered in test_run_python_inspect_source.py; these
    pin the tool-level wiring, including the inference rule that keeps an
    inspection from being mistaken for a delivery.
    """

    @staticmethod
    def _stage_png(conversation: Conversation, name: str = "source.png") -> str:
        from PIL import Image

        workdir = session_workdir(conversation.id)
        buffer = BytesIO()
        Image.new("RGB", (12, 8), (0, 128, 255)).save(buffer, format="PNG")
        (workdir / "inputs" / name).write_bytes(buffer.getvalue())
        return f"inputs/{name}"

    def test_inspect_file_returns_page_images_for_a_staged_input(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        relative = self._stage_png(conversation)

        result = _execute(tool, {"action": "inspect_file", "path": relative})

        assert result["ok"] is True
        assert result["render_hint"] == "source_inspect"
        assert result["_vision_images"][0].startswith("data:image/png;base64,")

    def test_inspect_file_without_path_points_at_list_files(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)

        result = _execute(tool, {"action": "inspect_file"})

        assert "path is required" in result["error"]
        assert "list_files" in result["error"]

    def test_non_integer_from_page_is_reported_not_raised(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        relative = self._stage_png(conversation)

        result = _execute(
            tool, {"action": "inspect_file", "path": relative, "from_page": "two"}
        )

        assert "from_page must be an integer" in result["error"]

    def test_from_page_infers_inspect_file_rather_than_delivering_the_source(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        """A dropped action must not publish an inspected input as a
        deliverable — ``path`` alone infers deliver_file, so ``from_page``
        has to outrank it."""
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        relative = self._stage_png(conversation)

        result = _execute(tool, {"path": relative, "from_page": 1})

        assert result["render_hint"] == "source_inspect"
        assert "asset" not in result
        assert tool.mutation_kind({"path": relative, "from_page": 1}) == "read"


class TestStageQuery:
    def test_exports_rows_to_csv(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        stub = _StubTableQuery(
            {
                "rows": [
                    {"study": "alpha", "outcome": "primary"},
                    {"study": "beta", "outcome": "secondary"},
                ],
                "columns": [{"name": "study"}, {"name": "outcome"}],
                "truncated": False,
            }
        )
        tool = _tool(db_session, project, admin_user, conversation, table_query=stub)

        result = _execute(
            tool,
            {"action": "stage_query", "sql": "SELECT * FROM trials", "filename": "trials"},
        )

        assert result["staged_path"] == "inputs/trials.csv"
        assert result["row_count"] == 2
        assert result["columns"] == ["study", "outcome"]
        assert stub.calls == ["SELECT * FROM trials"]
        assert stub.max_rows_calls == [100_000]
        staged = session_workdir(conversation.id) / "inputs" / "trials.csv"
        assert staged.read_bytes() == b"study,outcome\r\nalpha,primary\r\nbeta,secondary\r\n"

    def test_query_error_is_reported(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        stub = _StubTableQuery({"error": "Query failed: no such table"})
        tool = _tool(db_session, project, admin_user, conversation, table_query=stub)

        result = _execute(
            tool, {"action": "stage_query", "sql": "SELECT * FROM missing"}
        )

        assert result["error"] == "Query failed: no such table"

    def test_missing_surface_is_reported(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation, table_query=None)

        result = _execute(tool, {"action": "stage_query", "sql": "SELECT 1"})

        assert "not available" in result["error"]

    def test_records_per_export_row_counts_for_coverage_measurement(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        """Each successful export records its staged path and row count.

        The managed-pipeline artifact coverage gate reads this record after
        a scheduled run; identical re-exports reuse their staged path and
        must not double-count rows, distinct data under the same filename
        lands on a suffixed path and adds a second record, and failed
        queries record no export.
        """

        conversation = _conversation(db_session, project, admin_user)
        stub = _StubTableQuery(
            {
                "rows": [{"study": "alpha"}, {"study": "beta"}],
                "columns": [{"name": "study"}],
                "truncated": False,
            }
        )
        tool = _tool(db_session, project, admin_user, conversation, table_query=stub)
        first = _execute(
            tool,
            {"action": "stage_query", "sql": "SELECT * FROM trials", "filename": "trials"},
        )
        assert first["staged_path"] == "inputs/trials.csv"
        repeat = _execute(
            tool,
            {"action": "stage_query", "sql": "SELECT * FROM trials", "filename": "trials"},
        )
        assert repeat["staged_path"] == "inputs/trials.csv"

        assert load_stage_query_exports(conversation.id) == [
            {"staged_path": "inputs/trials.csv", "row_count": 2}
        ]

        different = _StubTableQuery(
            {
                "rows": [{"study": "gamma"}, {"study": "delta"}, {"study": "epsilon"}],
                "columns": [{"name": "study"}],
                "truncated": False,
            }
        )
        second_tool = _tool(
            db_session, project, admin_user, conversation, table_query=different
        )
        paginated = _execute(
            second_tool,
            {"action": "stage_query", "sql": "SELECT * FROM trials OFFSET 2", "filename": "trials"},
        )
        assert paginated["staged_path"] == "inputs/trials_2.csv"

        failing_tool = _tool(
            db_session,
            project,
            admin_user,
            conversation,
            table_query=_StubTableQuery({"error": "Query failed: no such table"}),
        )
        assert "error" in _execute(
            failing_tool, {"action": "stage_query", "sql": "SELECT * FROM missing"}
        )

        assert load_stage_query_exports(conversation.id) == [
            {"staged_path": "inputs/trials.csv", "row_count": 2},
            {"staged_path": "inputs/trials_2.csv", "row_count": 3},
        ]


class TestDeliverFile:
    def test_creates_governed_file_asset_with_provenance(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        workdir = session_workdir(conversation.id)
        (workdir / "outputs" / "report.txt").write_text("quarterly summary")

        result = _execute(
            tool,
            {
                "action": "deliver_file",
                "path": "outputs/report.txt",
                "display_name": "Quarterly report",
                "summary": "Generated from session test",
                "text": "quarterly summary",
            },
        )

        assert result["render_hint"] == "artifact_materialized"
        assert result["_provenance"]["emitted"] is True
        asset = result["asset"]
        assert asset["filename"] == "report.txt"
        assert asset["content_type"] == "text/plain"
        file_asset = db_session.get(FileAsset, uuid.UUID(asset["asset_id"]))
        assert file_asset is not None
        assert file_asset.name == "Quarterly report"
        assert get_object_storage().get(file_asset.blob_key) == b"quarterly summary"
        attached = db_session.exec(
            select(AgentProjectAsset)
            .where(AgentProjectAsset.conversation_id == conversation.id)
            .where(AgentProjectAsset.asset_id == file_asset.id)
        ).one()
        assert attached.metadata_json["source"] == "run_python_session"

    def test_refuses_escape_missing_and_empty(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        workdir = session_workdir(conversation.id)
        (workdir.parent / "outside.txt").write_text("nope")
        (workdir / "outputs" / "empty.bin").write_bytes(b"")

        escape = _execute(
            tool, {"action": "deliver_file", "path": "../outside.txt"}
        )
        assert "outside the session" in escape["error"]

        missing = _execute(
            tool, {"action": "deliver_file", "path": "outputs/nope.docx"}
        )
        assert "no such session file" in missing["error"]

        empty = _execute(
            tool, {"action": "deliver_file", "path": "outputs/empty.bin"}
        )
        assert "is empty" in empty["error"]

    def test_refuses_oversized_file(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        workdir = session_workdir(conversation.id)
        (workdir / "outputs" / "big.bin").write_bytes(b"x" * (2 * 1024 * 1024))
        monkeypatch.setattr(run_python_deliver_module, "MAX_DELIVER_BYTES", 1024 * 1024)

        oversized = _execute(
            tool, {"action": "deliver_file", "path": "outputs/big.bin"}
        )

        assert "exceeds the 1MB delivery limit" in oversized["error"]

    def test_refuses_corrupt_xlsx_delivery(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        workdir = session_workdir(conversation.id)
        (workdir / "outputs" / "broken.xlsx").write_bytes(
            b"PK\x03\x04not a complete workbook"
        )

        result = _execute(
            tool,
            {
                "action": "deliver_file",
                "path": "outputs/broken.xlsx",
                "content_type": (
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                ),
            },
        )

        assert result["error"].startswith("'broken.xlsx' is not a readable Excel workbook")

    def test_refuses_unverified_pptx_delivery(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        workdir = session_workdir(conversation.id)
        (workdir / "outputs" / "deck.pptx").write_bytes(b"pptx bytes")

        result = _execute(
            tool,
            {"action": "deliver_file", "path": "outputs/deck.pptx"},
        )

        assert "has not been render-verified" in result["error"]
        assert "verify_document" in result["error"]

    def test_delivers_render_verified_pptx_file(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        workdir = session_workdir(conversation.id)
        content = b"pptx bytes that verify_document already rendered"
        relative = "outputs/deck.pptx"
        (workdir / relative).write_bytes(content)
        record_document_verified(
            workdir,
            path=relative,
            sha256=hashlib.sha256(content).hexdigest(),
            rendered_pages=10,
        )

        result = _execute(
            tool,
            {
                "action": "deliver_file",
                "path": relative,
                "content_type": (
                    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                ),
            },
        )

        assert result["render_hint"] == "artifact_materialized"
        asset = result["asset"]
        assert asset["filename"] == "deck.pptx"
        assert asset["rendered_pages"] == 10

    def test_delivers_valid_xlsx_file(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        from openpyxl import Workbook, load_workbook

        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        workdir = session_workdir(conversation.id)
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Mappings"
        sheet.append(["source_label", "entity_type", "status"])
        sheet.append(["Semaglutide", "drug", "validated"])
        output = BytesIO()
        workbook.save(output)
        (workdir / "outputs" / "validated.xlsx").write_bytes(output.getvalue())

        result = _execute(
            tool,
            {
                "action": "deliver_file",
                "path": "outputs/validated.xlsx",
                "content_type": (
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                ),
            },
        )

        asset = result["asset"]
        file_asset = db_session.get(FileAsset, uuid.UUID(asset["asset_id"]))
        assert file_asset is not None
        delivered = get_object_storage().get(file_asset.blob_key)
        loaded = load_workbook(BytesIO(delivered), read_only=True)
        assert loaded.sheetnames == ["Mappings"]
        loaded.close()


class _CountingStorage:
    """Wraps the real object storage to count blob downloads."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.get_calls = 0

    def get(self, key: str) -> bytes:
        self.get_calls += 1
        return self._inner.get(key)

    def download_to(self, key: str, destination) -> int:
        self.get_calls += 1
        return self._inner.download_to(key, destination)


class TestStagingManifest:
    def test_repeat_calls_skip_storage_fetch_for_unchanged_assets(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Staged conversation inputs are downloaded once per session.

        The staging manifest records each asset's blob key, staged path, and
        size; repeat run/list_files calls skip the object-storage fetch while
        those are unchanged, and a deleted staged file forces a re-fetch.
        """
        conversation = _conversation(db_session, project, admin_user)
        tool = _tool(db_session, project, admin_user, conversation)
        workdir = session_workdir(conversation.id)
        (workdir / "outputs" / "report.txt").write_text("artifact body")
        delivered = _execute(
            tool, {"action": "deliver_file", "path": "outputs/report.txt"}
        )
        assert delivered["render_hint"] == "artifact_materialized"

        counting = _CountingStorage(get_object_storage())
        monkeypatch.setattr(
            run_python_staging_module, "get_object_storage", lambda: counting
        )

        first = _execute(tool, {"action": "list_files"})
        assert first["staged_inputs"], first
        assert counting.get_calls == 1

        second = _execute(tool, {"action": "list_files"})
        assert counting.get_calls == 1
        assert "staged_inputs" not in second

        staged_rel = first["staged_inputs"][0]["path"]
        (workdir / staged_rel).unlink()
        third = _execute(tool, {"action": "list_files"})
        assert counting.get_calls == 2
        assert third["staged_inputs"]


class TestDeliverFileDataProvenance:
    def test_warns_when_every_stage_query_failed(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        stub = _StubTableQuery({"error": "Query failed: no such table"})
        failing_tool = _tool(db_session, project, admin_user, conversation, table_query=stub)
        failed = _execute(
            failing_tool, {"action": "stage_query", "sql": "SELECT * FROM missing"}
        )
        assert failed["error"] == "Query failed: no such table"
        workdir = session_workdir(conversation.id)
        (workdir / "outputs" / "report.txt").write_text("revenue total: 42")

        # Deliver through a fresh tool instance: the failure record must
        # survive per-request tool construction via the session workdir JSON.
        delivering_tool = _tool(db_session, project, admin_user, conversation)
        result = _execute(
            delivering_tool, {"action": "deliver_file", "path": "outputs/report.txt"}
        )

        assert result["render_hint"] == "artifact_materialized"
        assert "1 failed, 0 succeeded" in result["data_provenance_warning"]
        assert "fabricated or placeholder figures" in result["data_provenance_warning"]

    def test_no_warning_after_successful_stage_query(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        stub = _StubTableQuery(
            {
                "rows": [{"study": "alpha"}],
                "columns": [{"name": "study"}],
                "truncated": False,
            }
        )
        tool = _tool(db_session, project, admin_user, conversation, table_query=stub)
        staged = _execute(
            tool, {"action": "stage_query", "sql": "SELECT * FROM trials"}
        )
        assert staged["row_count"] == 1
        workdir = session_workdir(conversation.id)
        (workdir / "outputs" / "report.txt").write_text("study count: 1")

        result = _execute(
            tool, {"action": "deliver_file", "path": "outputs/report.txt"}
        )

        assert result["render_hint"] == "artifact_materialized"
        assert "data_provenance_warning" not in result

    def test_one_success_clears_warning_after_earlier_failure(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        conversation = _conversation(db_session, project, admin_user)
        failing = _StubTableQuery({"error": "Query failed: timeout"})
        failing_tool = _tool(
            db_session, project, admin_user, conversation, table_query=failing
        )
        assert "error" in _execute(
            failing_tool, {"action": "stage_query", "sql": "SELECT * FROM slow"}
        )
        succeeding = _StubTableQuery(
            {"rows": [{"n": 1}], "columns": [{"name": "n"}], "truncated": False}
        )
        tool = _tool(
            db_session, project, admin_user, conversation, table_query=succeeding
        )
        assert "error" not in _execute(
            tool, {"action": "stage_query", "sql": "SELECT * FROM fast"}
        )
        workdir = session_workdir(conversation.id)
        (workdir / "outputs" / "report.txt").write_text("n: 1")

        result = _execute(
            tool, {"action": "deliver_file", "path": "outputs/report.txt"}
        )

        assert "data_provenance_warning" not in result
