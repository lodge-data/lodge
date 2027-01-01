"""Agent write tool for React app workspaces."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from fastapi import HTTPException

from backend.core.agent.app_workspace.building_guide import require_building_guide
from backend.core.agent.app_workspace.diagnostics import full_diagnostics, source_diagnostics
from backend.core.agent.app_workspace.manifest import workspace_manifest
from backend.core.agent.app_workspace.patch_reference import app_patch_reference
from backend.core.agent.app_workspace.preview_run import (
    request_preview_run,
    wait_for_open_app,
)
from backend.core.agent.app_workspace.write_summary import summarize_workspace_write
from backend.core.agent.asset_access import require_agent_asset
from backend.core.agent.contracts import Tool
from backend.core.agent.loop.vision import without_vision_keys
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.provenance import (
    emitter_from_invocation,
    provenance_marker,
    record_agent_action,
    record_direct_generation,
)
from backend.core.agent.tool_previews import control_preview
from backend.core.auth.asset_capability import require_assets_write
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.ide_filesystem import (
    canonical_package_json,
)
from backend.modules.app_workspaces.preview_steps import STEPS_SCHEMA, parse_steps
from backend.modules.app_workspaces.service import update_app_workspace
from backend.modules.app_workspaces.source_changes import plan_source_changes
from backend.modules.app_workspaces.source_diff import diff_source_trees
from backend.modules.assets import AssetKind

# Codex exposes command output to the model with a 10k-token default cap and
# relies on the caller to request another slice. Keep one JSON-encoded source
# chunk comfortably below that same budget so escaping cannot silently cut it.
READ_CHUNK_CHARS = 18_000
APP_READ_HISTORY_TOKENS = 10_000


class ControlAppWorkspaceTool(Tool):
    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        auth_user: AuthUser,
        fallback_workspace_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user
        self._fallback_workspace_id = fallback_workspace_id

    def name(self) -> str:
        return "control_app_workspace"

    def history_token_budget(self) -> int | None:
        return APP_READ_HISTORY_TOKENS

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Edit or request an approved run of a React app workspace. Running the "
                "preview executes project-authored code, which may invoke governed actions, "
                "so run_preview is operator-gated like other controls. A run answers with what the "
                "app showed: build and runtime errors, the steps, the text and a picture. Send "
                "run_after with an edit to save it and see it in one call.\n\n"
                + app_patch_reference()
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "apply_patch",
                            "update_files",
                            "replace_dependencies",
                            "rename",
                            "run_preview",
                        ],
                    },
                    "workspace_id": {"type": "string"},
                    "expected_revision": {"type": "integer", "minimum": 1},
                    "guide_key": {
                        "type": "string",
                        "description": (
                            "Required by apply_patch and update_files. Printed by "
                            "query_app_workspace action=read_building_guide, the rules for how "
                            "a Lodge app looks, reads data and saves."
                        ),
                    },
                    "files_upsert": {
                        "type": "object",
                        "description": (
                            "Whole contents of only the files to create or rewrite, keyed by "
                            "path. Never resend unchanged files; prefer apply_patch to edit an "
                            "existing file."
                        ),
                        "additionalProperties": {"type": "string"},
                    },
                    "patch": {
                        "type": "string",
                        "description": (
                            "A standard unified diff (git diff output, the default) or a "
                            "'*** Begin Patch' envelope, as described above. This is the "
                            "preferred way to edit files that already exist."
                        ),
                    },
                    "directories_upsert": {"type": "array", "items": {"type": "string"}},
                    "delete_paths": {"type": "array", "items": {"type": "string"}},
                    "restore_older_files": {
                        "type": "boolean",
                        "description": (
                            "update_files refuses a file that is an earlier version of itself, "
                            "because it undoes newer edits. Set true only when undoing them is "
                            "what the person asked for."
                        ),
                    },
                    "dependencies": {"type": "object", "additionalProperties": {"type": "string"}},
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "run_after": {
                        "type": "boolean",
                        "description": (
                            "With apply_patch, update_files or replace_dependencies: run the "
                            "saved app, with steps if given, and return what it showed."
                        ),
                    },
                    "steps": STEPS_SCHEMA,
                },
                "required": ["action"],
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        try:
            result = await asyncio.to_thread(self._execute_sync, tool_input)
        except Exception as exc:  # noqa: BLE001 - tool errors are structured for the model
            return {"error": str(exc)}
        if _runs_app(tool_input):
            return await asyncio.to_thread(self._with_what_it_showed, result)
        return result

    def _with_what_it_showed(self, result: dict[str, Any]) -> dict[str, Any]:
        """The result with the run's report, when a page already has the app open.

        Otherwise the command goes to the chat as it is: opening the app there is
        what lets it run at all.
        """

        command = result["command"]
        if not wait_for_open_app(
            uuid.UUID(command["workspace_id"]), int(command["workspace_revision"])
        ):
            return result
        with self._session_factory() as session:
            workspace = self._workspace(session, {"workspace_id": command["workspace_id"]})
            shown = full_diagnostics(workspace)
        edited = result.pop("_edit_summary", None)
        if edited is None:
            # The page has run it, so the command would only run it again.
            return {
                key: value
                for key, value in {**result, **shown}.items()
                if key not in {"_llm_summary", "command", "render_hint"}
            }
        return {
            **result,
            **shown,
            "command": {**command, "action": result["action"], "run": False, "reload": True},
            "_llm_summary": (
                f"{edited}\n\nThe saved app ran. What it showed:\n"
                f"{json.dumps(without_vision_keys(shown), default=str)}"
            ),
        }

    def _execute_sync(self, tool_input: dict[str, Any]) -> Any:
        action = str(tool_input.get("action") or "")
        with self._session_factory() as session:
            workspace = self._workspace(session, tool_input)
            self._require_editor(session, workspace)
            if action == "run_preview":
                return request_preview_run(
                    session,
                    workspace,
                    tool_input,
                    invocation_context=self._invocation_context,
                    user_id=self._user_id,
                )
            # Before the save, so a bad step cannot leave the edit saved and unreported.
            parse_steps(tool_input.get("steps"))
            # The tree as it stands, kept to diff against once the write lands.
            # Taken from the row rather than reconstructed afterwards, because
            # update_app_workspace mutates this instance in place.
            source_before = dict(workspace.source_files)
            before = (workspace.revision, workspace.name, workspace.description)
            source_files = None
            source_directories = None
            dependencies = None
            name = None
            description = None
            if action in {"apply_patch", "update_files"}:
                require_building_guide(tool_input.get("guide_key"))
                if action == "apply_patch" and not tool_input.get("patch"):
                    raise ValueError("apply_patch requires a non-empty patch")
                planned = plan_source_changes(
                    workspace,
                    patch=tool_input.get("patch") if action == "apply_patch" else None,
                    files_upsert=tool_input.get("files_upsert")
                    if action == "update_files"
                    else None,
                    directories_upsert=tool_input.get("directories_upsert")
                    if action == "update_files"
                    else None,
                    delete_paths=tool_input.get("delete_paths")
                    if action == "update_files"
                    else None,
                )
                source_files = planned.source_files
                source_directories = planned.source_directories
                dependencies = planned.dependencies
            elif action == "replace_dependencies":
                dependencies = tool_input.get("dependencies")
                if not isinstance(dependencies, dict):
                    raise ValueError("dependencies must be an object")
                source_files = dict(workspace.source_files)
                source_files["package.json"] = canonical_package_json(
                    source_files.get("package.json"), dependencies
                )
            elif action == "rename":
                name = tool_input.get("name")
                description = tool_input.get("description")
                if name is None and description is None:
                    raise ValueError("rename requires name and/or description")
            else:
                raise ValueError(f"unknown action: {action!r}")

            emitter = emitter_from_invocation(
                self._invocation_context,
                fallback_user_id=self._user_id,
            )
            updated = update_app_workspace(
                session,
                workspace=workspace,
                actor_id=self._user_id,
                expected_revision=tool_input.get("expected_revision"),
                name=str(name) if name is not None else None,
                description=str(description) if description is not None else None,
                source_files=source_files,
                source_directories=source_directories,
                dependencies=dependencies,
                emitter=emitter,
                tool_name=self.name(),
                sent_whole=(tool_input.get("files_upsert") or ())
                if action == "update_files" and tool_input.get("restore_older_files") is not True
                else (),
            )
            if action != "rename":
                emitted = record_direct_generation(
                    session,
                    context=self._invocation_context,
                    target_kind=AssetKind.APP_WORKSPACE,
                    target_id=updated.id,
                    action=action,
                    tenant_id=updated.tenant_id,
                    user_id=self._user_id,
                    target_locator=None,
                    traceability="whole_asset",
                    extra={"revision": updated.revision},
                )
            else:
                emitted = record_agent_action(
                    session,
                    context=self._invocation_context,
                    target_kind=AssetKind.APP_WORKSPACE,
                    target_id=updated.id,
                    action=action,
                    tenant_id=updated.tenant_id,
                    user_id=self._user_id,
                    target_locator=None,
                )
            session.commit()
            session.refresh(updated)
            # Display data, on the UI half of the result only. The keys below
            # without a leading underscore reach the browser; _llm_summary
            # replaces the model's entire copy. The agent wrote this patch, so
            # re-reading its own diff on every later turn buys nothing, and a
            # rendered diff is the single most expensive thing that could ride
            # in history. See split_tool_result_payload.
            # A rename touches no source, so it has neither a diff nor
            # diagnostics to report. Both are computed once here: analysis is
            # four regex sweeps of the whole tree, and it used to run a second
            # time inside the model summary.
            is_rename = action == "rename"
            changes = (
                None if is_rename else diff_source_trees(source_before, dict(updated.source_files))
            )
            diagnostics = None if is_rename else source_diagnostics(updated)
            payload: dict[str, Any] = {
                "action": action,
                "workspace": workspace_manifest(updated),
                **({} if diagnostics is None else {"diagnostics": diagnostics}),
                **({} if changes is None else {"changes": changes}),
                "render_hint": "app_workspace_command",
                "command": {
                    "action": action,
                    "open_workspace": "app",
                    "workspace_id": str(updated.id),
                    "workspace_name": updated.name,
                    "reload": True,
                },
                # Never reaches the browser: the leading underscore is what
                # split_tool_result_payload strips from the UI copy.
                "_llm_summary": summarize_workspace_write(
                    action,
                    updated,
                    changes,
                    diagnostics,
                    unchanged=before == (updated.revision, updated.name, updated.description),
                ),
            }
            records = 1 if emitted else 0
            if not _runs_app(tool_input):
                return provenance_marker(payload, records=records)
            ran = request_preview_run(
                session,
                updated,
                {"expected_revision": updated.revision, "steps": tool_input.get("steps")},
                invocation_context=self._invocation_context,
                user_id=self._user_id,
            )
            edited = payload["_llm_summary"]
            return provenance_marker(
                {
                    **payload,
                    "command": ran["command"],
                    "_edit_summary": edited,
                    "_llm_summary": f"{edited}\n{ran['_llm_summary']}",
                },
                records=records,
            )

    def _require_editor(self, session, workspace: AppWorkspace) -> None:
        # app.write, matching backend/api/workspaces/app.py. Write grade, so the
        # admitted set is what the editor rank admitted.
        require_project_capabilities(
            session,
            self._project_id,
            self._auth_user,
            "app.write",
            action="modify this app workspace",
        )
        try:
            require_assets_write(
                session,
                project_id=self._project_id,
                asset_kind=AssetKind.APP_WORKSPACE,
                asset_ids=[workspace.id],
            )
        except HTTPException as exc:
            raise ValueError(exc.detail) from exc
        verify_project_irb_active(
            session,
            self._project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            self._project_id,
            self._auth_user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

    def _workspace(self, session, tool_input: dict[str, Any]) -> AppWorkspace:
        raw = tool_input.get("workspace_id") or self._fallback_workspace_id
        try:
            workspace_id = uuid.UUID(str(raw))
        except (TypeError, ValueError) as exc:
            raise ValueError("workspace_id must be a UUID") from exc
        row = visible_scoped_row_or_none(session, AppWorkspace, workspace_id)
        if row is None or row.project_id != self._project_id:
            raise ValueError("App workspace not found")
        require_agent_asset(
            session,
            project_id=self._project_id,
            asset_kind=AssetKind.APP_WORKSPACE,
            asset_id=row.id,
            user=self._auth_user,
            detail="App workspace not found",
        )
        return row

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "asset_state"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return control_preview(
            tool_input,
            workspace_kind="app_workspace",
            mutation_kind=self.mutation_kind(tool_input),
            # An edit that also runs the app is judged as the run it asks for.
            irreversible_actions=(str(tool_input.get("action")),) if _runs_app(tool_input) else (),
        )


def _runs_app(tool_input: dict[str, Any]) -> bool:
    action = tool_input.get("action")
    return action == "run_preview" or (
        tool_input.get("run_after") is True
        and action in {"apply_patch", "update_files", "replace_dependencies"}
    )


__all__ = ["ControlAppWorkspaceTool"]
