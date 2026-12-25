"""Agent tool: sandboxed Python sessions for general artifact production.

The agent's code-interpreter surface. Conversation input assets are staged as
real files under ``inputs/``; agent code runs in a resource-limited subprocess
with a persistent working directory so it can iterate (run, read the traceback,
fix, re-run); finished files are delivered through the same governed File-asset
materialization path the rest of the platform uses, with emitter provenance and
lineage. Deliberately format-agnostic: bytes in, bytes out.
"""

from __future__ import annotations

import asyncio
import csv
import io
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import PermissionMode, ToolPreview
from backend.core.agent.run_python.deliver import deliver_session_file
from backend.core.agent.run_python.deliver_table import deliver_session_table
from backend.core.agent.run_python.input_staging import stage_conversation_inputs
from backend.core.agent.run_python.provenance_records import (
    record_document_verified,
    record_stage_query_outcome,
)
from backend.core.agent.run_python.session_executor import (
    list_session_files,
    run_session_code,
    session_workdir,
    stage_bytes,
    validate_session_code,
)
from backend.core.agent.run_python.session_packages import (
    execute_package_install,
    install_audited_packages,
    package_install_preview,
    staged_session_packages,
)
from backend.core.agent.run_python.text_pages import (
    attach_stdout_continuation,
    read_text_page,
)
from backend.core.agent.run_python.tool_helpers import (
    column_names,
    format_run_error,
    resolve_action,
    run_summary,
)
from backend.core.agent.run_python.tool_schema import run_python_schema
from backend.core.auth.base import AuthUser
from backend.core.sandbox.egress_broker import EgressBroker
from backend.core.sandbox.egress_broker import default_socket_path as egress_socket_path
from backend.core.sandbox.egress_policy import project_egress_allowlist
from backend.core.sandbox.package_resolver import PackageResolutionError
from backend.models.assets.edges import EMITTER_KIND_AGENT, EmitterEnvelope

_MAX_STAGE_QUERY_ROWS = 100_000
_PREVIEW_CHARS = 4_000


class RunPythonTool(Tool):
    """Run sandboxed Python over staged files and deliver finished artifacts."""

    def __init__(
        self,
        *,
        session_factory,
        conversation_id: uuid.UUID,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        auth_user: AuthUser | None,
        table_query: Any | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._conversation_id = conversation_id
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user
        self._table_query = table_query

    def _is_unattended(self) -> bool:
        """Whether this call has an operator who could answer a prompt.

        Read per call from the invocation context, not stored at
        construction: the mode belongs to the run, and the registry
        builds tools once. Defaults to attended, so a missing context
        prompts rather than silently widening what the sandbox may reach.
        """
        context = self._invocation_context
        mode = context.permission_mode if context is not None else None
        return PermissionMode.parse(mode) is PermissionMode.AUTO

    def name(self) -> str:
        return "run_python"

    def schema(self) -> dict[str, Any]:
        return run_python_schema(max_stage_query_rows=_MAX_STAGE_QUERY_ROWS)

    def search_hint(self) -> str | None:
        return "run python code on files to generate any artifact"

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # Resolve, don't read raw: a missing action that defaults to
        # deliver_file must still be gated as an asset write.
        # plan_deliverable stays "read": it writes only session-local
        # planning state (no project asset), and a non-read kind would
        # be rejected by the provenance contract it has no marker for.
        if resolve_action(tool_input) == "install_packages":
            return "package_install"
        return (
            "asset_write"
            if resolve_action(tool_input) in {"deliver_file", "deliver_table"}
            else "read"
        )

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        """Describe a delivery; running code is not gated.

        Iterating on code is how this tool works -- run, read the
        traceback, fix, re-run -- and prompting on every execution would
        make the agent unusable and train the operator to approve without
        reading. Nothing durable happens until the file or table is
        delivered, so the prompt lives there instead.
        """
        action = resolve_action(tool_input)
        if action == "install_packages":
            return package_install_preview(tool_input)
        if action not in {"deliver_file", "deliver_table"}:
            return None

        title = str(tool_input.get("display_name") or "").strip()
        details: list[tuple[str, str]] = []

        if action == "deliver_table":
            name = title or "(unnamed table)"
            details.append(("action", "deliver_table"))
            return ToolPreview(
                summary=f"Register DataTable {name!r} from the session workspace",
                subject=f"datatable:{name}",
                details=details,
            )

        path = str(tool_input.get("path") or "").strip()
        name = title or path or "(unnamed file)"
        # Redelivering an existing filename revises in place; that is a
        # materially different act from creating a new asset, so the
        # operator needs to see which one they are approving.
        revising = not tool_input.get("deliver_as_new")
        details.append(("file", path or "(unspecified)"))
        if summary := str(tool_input.get("summary") or "").strip():
            details.append(("summary", summary))
        details.append(
            ("mode", "revise in place if already delivered" if revising else "new asset")
        )
        return ToolPreview(
            summary=f"Deliver {name!r} as a downloadable project asset",
            subject=f"asset:{name}",
            details=details,
            # Revisions bump a version and keep links valid; a brand new
            # asset is likewise removable. Neither destroys prior content.
            reversible=True,
        )

    async def execute(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        if resolve_action(tool_input) != "install_packages":
            return await asyncio.to_thread(self._execute_sync, tool_input)
        return await execute_package_install(self._execute_sync, tool_input)

    def _execute_sync(
        self, tool_input: dict[str, Any], cancel_event: threading.Event | None = None
    ) -> dict[str, Any]:
        action = resolve_action(tool_input)
        try:
            if action == "run":
                return self._run(tool_input)
            if action == "install_packages":
                requirements = tool_input.get("requirements")
                if not isinstance(requirements, list):
                    raise ValueError("requirements must be a list of package requirements")
                return install_audited_packages(self, requirements, cancel_event)
            if action == "list_files":
                return self._list_files()
            if action == "read_text":
                return read_text_page(session_workdir(self._conversation_id), tool_input)
            if action == "stage_query":
                return self._stage_query_with_provenance(tool_input)
            if action == "verify_document":
                return self._verify_document(tool_input)
            if action == "inspect_file":
                return self._inspect_file(tool_input)
            if action == "convert_document":
                return self._convert_document(tool_input)
            if action == "plan_deliverable":
                return self._plan_deliverable(tool_input)
            if action == "mark_section_drafted":
                return self._mark_section_drafted(tool_input)
            if action == "deliver_file":
                return self._deliver_file(tool_input)
            if action == "deliver_table":
                return self._deliver_table(tool_input)
            return {"error": f"unknown action {action!r}"}
        except HTTPException as exc:
            return {"error": str(exc.detail)}
        except (ValueError, PackageResolutionError) as exc:
            return {"error": str(exc)}

    # -- actions ---------------------------------------------------------

    def _run(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        workdir = session_workdir(self._conversation_id)
        with staged_session_packages(self._conversation_id, workdir) as (package_path, roots):
            return self._run_staged(tool_input, workdir, package_path, frozenset(roots))

    def _run_staged(
        self,
        tool_input: dict[str, Any],
        workdir: Path,
        package_path: Path | None,
        roots: frozenset[str],
    ) -> dict[str, Any]:
        code = str(tool_input.get("code") or "")
        validate_session_code(code, package_roots=roots)
        staged = self.stage_conversation_inputs(workdir)
        with EgressBroker(
            socket_path=egress_socket_path(),
            conversation_id=self._conversation_id,
            unattended=self._is_unattended(),
            project_allowlist=project_egress_allowlist(self._session_factory, self._project_id),
        ) as broker:
            if package_path is None:
                result = run_session_code(workdir, code, broker=broker)
            else:
                result = run_session_code(
                    workdir, code, broker=broker, package_path=package_path, package_roots=roots
                )
            hosts_fetched = list(broker.hosts_fetched)
        payload: dict[str, Any] = {
            "ok": result.ok,
            "stdout": result.stdout,
            "files_created": result.files_created,
            "files_changed": result.files_changed,
        }
        if hosts_fetched:
            # Surfaced so an operator who approved one host can see what
            # the run actually reached without reading the transcript.
            payload["hosts_fetched"] = hosts_fetched
        if staged:
            payload["staged_inputs"] = staged
        if result.stdout_truncated:
            payload["stdout_truncated"] = True
        if result.stderr.strip():
            payload["stderr"] = result.stderr[:_PREVIEW_CHARS]
        if result.error is not None:
            payload["error"] = format_run_error(result.error)
        else:
            preview = result.stdout.strip()[:_PREVIEW_CHARS]
            if preview:
                payload["preview_text"] = preview
            payload["message"] = run_summary(result.files_created, result.files_changed)
        attach_stdout_continuation(
            payload,
            workdir=workdir,
            stdout=result.stdout,
            tool_call_id=(
                self._invocation_context.tool_call_id
                if self._invocation_context is not None
                else None
            ),
            capture_complete=not result.stdout_truncated,
        )
        return payload

    def _list_files(self) -> dict[str, Any]:
        workdir = session_workdir(self._conversation_id)
        staged = self.stage_conversation_inputs(workdir)
        payload: dict[str, Any] = {"files": list_session_files(workdir)}
        if staged:
            payload["staged_inputs"] = staged
        return payload

    def _stage_query_with_provenance(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Record query outcomes so downstream checks can audit data coverage.

        RunPythonTool is rebuilt for every chat request (see context.py), so
        instance counters would forget failures from earlier operator turns.
        The record lives in a small JSON next to the session workdir instead:
        it shares the conversation session's lifetime and TTL sweep, and sits
        outside the sandbox jail root so session code cannot rewrite its own
        provenance record. Beyond success/failure counts (used by
        deliver_file's fabrication warning), each successful export records
        its staged filename and row count so the managed-pipeline artifact
        coverage gate can compare delivered artifacts against the total rows
        the session actually exported.
        """
        workdir = session_workdir(self._conversation_id)
        try:
            result = self._stage_query(tool_input)
        except Exception:
            record_stage_query_outcome(workdir, ok=False)
            raise
        ok = "error" not in result
        export = None
        if ok:
            export = {
                "staged_path": str(result.get("staged_path") or ""),
                "row_count": int(result.get("row_count") or 0),
            }
        record_stage_query_outcome(workdir, ok=ok, export=export)
        return result

    def _stage_query(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        if self._table_query is None:
            return {"error": "project table queries are not available in this conversation"}
        sql = str(tool_input.get("sql") or "").strip()
        if not sql:
            return {"error": "sql is required for stage_query"}
        filename = str(tool_input.get("filename") or "query_result.csv").strip()
        if not filename.lower().endswith(".csv"):
            filename = f"{filename}.csv"
        result = self._table_query.execute_select_only(sql, max_rows=_MAX_STAGE_QUERY_ROWS)
        if not isinstance(result, dict) or result.get("error"):
            message = result.get("error") if isinstance(result, dict) else "query failed"
            return {"error": str(message)}
        rows = result.get("rows") or []
        columns = column_names(result.get("columns"), rows)
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            if isinstance(row, dict):
                writer.writerow({key: row.get(key) for key in columns})
        workdir = session_workdir(self._conversation_id)
        staged_path = stage_bytes(workdir, filename, buffer.getvalue().encode("utf-8"))
        return {
            "staged_path": staged_path,
            "row_count": len(rows),
            "columns": columns,
            "truncated": bool(result.get("truncated")),
            "message": f"Exported {len(rows)} rows to {staged_path}.",
        }

    def _verify_document(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Render + structurally inspect a session .docx before delivery.

        Server-side render (the sandbox cannot reach the UNO sidecar): the
        agent authors the file in a ``run`` action, then calls this to get a
        structural report and — for vision-capable models — rendered pages.
        """
        from backend.core.agent.run_python.verify import verify_document

        relative = str(tool_input.get("path") or "")
        if not relative.strip():
            return {"error": "path is required for verify_document (e.g. outputs/report.docx)"}
        workdir = session_workdir(self._conversation_id)
        result = verify_document(workdir, relative)
        if isinstance(result, dict) and result.get("ok"):
            rendered_pages = int(result.get("rendered_page_count") or 0)
            # Only an actual render counts as verification. A verify that
            # rendered nothing (renderer unavailable) leaves no record, so a
            # document the agent could not actually see cannot satisfy the
            # completion gate — it must surface the renderer problem instead
            # of shipping an unseen document.
            if rendered_pages > 0:
                record_document_verified(
                    workdir,
                    path=relative,
                    rendered_pages=rendered_pages,
                    sha256=str(result.get("sha256") or ""),
                )
        return result

    def _inspect_file(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Render any session file to page images so the agent can see it.

        The read-path counterpart to verify_document: attachments staged
        into inputs/ are otherwise opaque bytes the agent can only extract
        text from, which makes any claim about how a source *looks*
        unfounded. Renders server-side (the sandbox cannot reach UNO).
        """
        from backend.core.agent.run_python.inspect_source import inspect_file

        relative = str(tool_input.get("path") or "")
        if not relative.strip():
            return {
                "error": (
                    "path is required for inspect_file "
                    "(e.g. inputs/source.pdf); call action=list_files to see "
                    "what is staged."
                )
            }
        raw_from_page = tool_input.get("from_page")
        try:
            from_page = int(raw_from_page) if raw_from_page is not None else 1
        except (TypeError, ValueError):
            return {"error": f"from_page must be an integer; got {raw_from_page!r}"}
        workdir = session_workdir(self._conversation_id)
        # Attachments are staged lazily, so an inspect before any run would
        # otherwise miss files the user attached this turn.
        self.stage_conversation_inputs(workdir)
        return inspect_file(workdir, relative, from_page=from_page)

    def _convert_document(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Convert a session document to pdf/html/txt/odt/docx via the UNO sidecar."""
        from backend.core.agent.run_python.verify import convert_document

        relative = str(tool_input.get("path") or "")
        if not relative.strip():
            return {"error": "path is required for convert_document"}
        to_format = str(tool_input.get("to_format") or "")
        workdir = session_workdir(self._conversation_id)
        return convert_document(workdir, relative, to_format)

    def _deliver_file(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        emitter = EmitterEnvelope(
            emitter_kind=EMITTER_KIND_AGENT,
            user_id=self._user_id,
            model_id=(
                self._invocation_context.model_id if self._invocation_context is not None else None
            ),
            conversation_id=self._conversation_id,
            tool_name=self.name(),
            turn_index=(
                self._invocation_context.turn_index
                if self._invocation_context is not None
                else None
            ),
            extra={"generation_source": "run_python"},
        )
        return deliver_session_file(
            session_factory=self._session_factory,
            conversation_id=self._conversation_id,
            project_id=self._project_id,
            user_id=self._user_id,
            auth_user=self._auth_user,
            emitter=emitter,
            tool_input=tool_input,
        )

    def _deliver_table(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        return deliver_session_table(
            session_factory=self._session_factory,
            conversation_id=self._conversation_id,
            project_id=self._project_id,
            user_id=self._user_id,
            auth_user=self._auth_user,
            tool_input=tool_input,
            context=self._invocation_context,
        )

    def _plan_deliverable(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        from backend.core.agent.run_python.deliverable_plan import (
            register_deliverable_plan,
        )

        return register_deliverable_plan(
            session_factory=self._session_factory,
            conversation_id=self._conversation_id,
            project_id=self._project_id,
            auth_user=self._auth_user,
            user_id=self._user_id,
            tool_input=tool_input,
        )

    def _mark_section_drafted(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        from backend.core.agent.run_python.deliverable_plan import (
            mark_section_drafted,
        )

        return mark_section_drafted(
            conversation_id=self._conversation_id,
            tool_input=tool_input,
        )

    # -- staging ---------------------------------------------------------

    def stage_conversation_inputs(self, workdir: Path) -> list[dict[str, Any]]:
        """Stage governed chat inputs into a compatible conversation workdir."""
        return stage_conversation_inputs(
            session_factory=self._session_factory,
            project_id=self._project_id,
            user_or_id=self._auth_user or self._user_id,
            conversation_id=self._conversation_id,
            workdir=workdir,
        )
