"""Mutable transform workspace agent tool."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlmodel import col, select

from backend.core.agent import permissions
from backend.core.agent.asset_access import admitted_agent_rows, require_agent_asset
from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.project_capabilities import require_project_capabilities
from backend.core.agent.provenance import emitter_from_invocation
from backend.core.agent.tool_previews import control_preview
from backend.core.agent.transform.control_schema import build_transform_control_schema
from backend.core.agent.transform.control_writes import create_transform, edit_transform_source
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.policies.compliance_gates import (
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.policies.project_policy import ProjectPolicyOperation
from backend.models.assets.versions import AssetVersion
from backend.models.transforms.schemas import TransformUpdate
from backend.models.transforms.storage import Transform, TransformKind
from backend.models.transforms.validation import transform_source_warnings
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write
from backend.modules.transforms.input_contract import (
    TransformInputContractError,
    validate_transform_inputs,
)
from backend.modules.versions import TransformSnapshotError, snapshot_transform

logger = logging.getLogger(__name__)


def _source_warnings(transform: Transform) -> list[str]:
    return transform_source_warnings(
        kind=transform.kind,
        source_code=transform.source_code or "",
        inputs=transform.inputs or [],
    )


class TransformControlTool(Tool):
    """Open a transform in the workspace pane, read source, run it,
    edit/source/schedule it, and walk version history.
    """

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        user: AuthUser,
        fallback_workspace_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._user = user
        self._fallback_workspace_id = fallback_workspace_id

    def name(self) -> str:
        return "control_transform_workspace"

    def schema(self) -> dict[str, Any]:
        return build_transform_control_schema()

    async def execute(self, tool_input: dict) -> Any:
        try:
            with self._session_factory() as session:
                require_project_capabilities(
                    session,
                    self._project_id,
                    self._user,
                    "transform.write",
                    action="modify transforms",
                )
            action = tool_input.get("action")
            if action == "list":
                return self._list_transforms()
            if action == "create":
                return self._create(tool_input)
            if action == "open":
                return self._open(tool_input)
            if action == "read_source":
                return self._read_source(tool_input)
            if action in {"replace_source", "append_source"}:
                return self._edit_source(tool_input, append=action == "append_source")
            if action == "update_inputs":
                return self._update_inputs(tool_input)
            if action == "run":
                return self._run(tool_input)
            if action == "schedule":
                return self._schedule(tool_input)
            if action == "list_versions":
                return self._list_versions(tool_input)
            if action == "read_version":
                return self._read_version(tool_input)
            return {"error": f"Unsupported action: {action}"}
        except (HTTPException, ValueError, ValidationError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            return {"error": detail}

    # ----- Helpers ----------------------------------------------------

    def _resolve_transform_id(self, tool_input: dict) -> uuid.UUID:
        raw = tool_input.get("transform_id") or self._fallback_workspace_id
        if not raw:
            raise ValueError("transform_id is required (no active transform to fall back to)")
        try:
            return uuid.UUID(str(raw))
        except ValueError as exc:
            raise ValueError("transform_id is not a valid UUID") from exc

    def _load_transform(self, tool_input: dict) -> Transform:
        with self._session_factory() as session:
            return self._load_transform_in_session(session, tool_input)

    def _load_transform_in_session(self, session, tool_input: dict) -> Transform:
        transform_id = self._resolve_transform_id(tool_input)
        row = session.get(Transform, transform_id)
        if row is None or row.project_id != self._project_id:
            # Cross-project transform_id collapses to the same
            # 'not found' as a missing id (anti-enumeration).
            raise ValueError("Transform not found")
        require_agent_asset(
            session,
            project_id=self._project_id,
            asset_kind=AssetKind.TRANSFORM,
            asset_id=row.id,
            user=self._user,
            detail="Transform not found",
        )
        return row

    # ----- Actions ----------------------------------------------------

    def _list_transforms(self) -> dict[str, Any]:
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.TRANSFORM_READ,
            )
            rows = admitted_agent_rows(
                session,
                project_id=self._project_id,
                asset_kind=AssetKind.TRANSFORM,
                statement=select(Transform)
                .where(
                    Transform.project_id == self._project_id,
                    col(Transform.archived_at).is_(None),
                )
                .order_by(col(Transform.updated_at).desc(), col(Transform.id)),
                user=self._user,
                limit=100,
            )
            return {
                "render_hint": "transform_list",
                "transforms": [
                    {
                        "id": str(row.id),
                        "display_name": row.display_name,
                        "kind": row.kind,
                        "version": row.version,
                        "last_run_at": (row.last_run_at.isoformat() if row.last_run_at else None),
                    }
                    for row in rows
                ],
            }

    def _create(self, tool_input: dict) -> dict[str, Any]:
        return create_transform(self, tool_input)

    def _open(self, tool_input: dict) -> dict[str, Any]:
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.TRANSFORM_READ,
            )
            transform = self._load_transform_in_session(session, tool_input)
            return self._workspace_result(transform, action="open")

    def _read_source(self, tool_input: dict) -> dict[str, Any]:
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.TRANSFORM_READ,
            )
            transform = self._load_transform_in_session(session, tool_input)
            return {
                "render_hint": "transform_source",
                "transform": {
                    "id": str(transform.id),
                    "display_name": transform.display_name,
                    "kind": transform.kind,
                    "version": transform.version,
                    "inputs": transform.inputs or [],
                },
                "source_code": transform.source_code or "",
            }

    def _edit_source(self, tool_input: dict, *, append: bool) -> dict[str, Any]:
        return edit_transform_source(self, tool_input, append=append)

    def _update_inputs(self, tool_input: dict) -> dict[str, Any]:
        transform_id = self._resolve_transform_id(tool_input)
        next_inputs = tool_input.get("inputs")
        if not isinstance(next_inputs, list):
            return {"error": "inputs is required (array)"}
        try:
            update = TransformUpdate(inputs=next_inputs)
        except ValidationError as exc:
            return {"error": str(exc)}
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.TRANSFORM_WRITE,
            )
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.TRANSFORM_WRITE,
            )
            transform = visible_scoped_row_or_none(session, Transform, transform_id)
            if transform is None or transform.project_id != self._project_id:
                return {"error": "Transform not found"}
            try:
                validate_transform_inputs(
                    session,
                    project_id=self._project_id,
                    inputs=update.inputs or [],
                )
            except TransformInputContractError as exc:
                return {"error": str(exc)}
            if (update.inputs or []) == (transform.inputs or []):
                return self._workspace_result(transform, action="update_inputs")
            # Fork before the provenance write so the operation and the input
            # edit name the same row; a branch cannot mutate the Main one.
            transform = ensure_working_copy(
                session,
                transform,
                resource_kind=AssetKind.TRANSFORM.value,
                display_name=transform.display_name,
                actor_id=self._user_id,
            )
            record_asset_state_write(
                session,
                target_kind=AssetKind.TRANSFORM,
                target_id=transform.id,
                project_id=transform.project_id,
                tenant_id=transform.tenant_id,
                actor_id=self._user_id,
                operation_type="agent_edit",
                tool_name="transform_control.update_inputs",
                unit_key="asset:whole",
                locator={},
                emitter=emitter_from_invocation(
                    self._invocation_context, fallback_user_id=self._user_id
                ),
            )
            transform.inputs = update.inputs or []
            transform.version = (transform.version or 1) + 1
            session.add(transform)
            session.flush()
            try:
                snapshot_transform(
                    session,
                    transform.id,
                    label="agent input edit",
                    actor_id=self._user_id,
                )
            except TransformSnapshotError:
                logger.exception("failed to capture agent input edit snapshot %s", transform.id)
                session.rollback()
                return {"error": "snapshot failed"}
            publish_and_persist(
                session,
                build_domain_event(
                    verb="transform.agent_update_inputs",
                    asset_kind=AssetKind.TRANSFORM.value,
                    asset_id=transform.id,
                    project_id=self._project_id,
                    actor_id=self._user_id,
                    payload={"input_count": len(transform.inputs or [])},
                ),
            )
            session.commit()
            session.refresh(transform)
            return self._workspace_result(transform, action="update_inputs")

    def _schedule(self, tool_input: dict) -> dict[str, Any]:
        transform_id = self._resolve_transform_id(tool_input)
        if "schedule_cron" not in tool_input and "auto_rerun_on_upstream" not in tool_input:
            return {"error": "schedule_cron or auto_rerun_on_upstream is required"}
        update_payload: dict[str, Any] = {}
        if "schedule_cron" in tool_input:
            update_payload["schedule_cron"] = tool_input.get("schedule_cron")
        if "auto_rerun_on_upstream" in tool_input:
            auto_rerun = tool_input.get("auto_rerun_on_upstream")
            if not isinstance(auto_rerun, bool):
                return {"error": "auto_rerun_on_upstream must be a boolean"}
            update_payload["auto_rerun_on_upstream"] = auto_rerun
        try:
            update = TransformUpdate(**update_payload)
        except ValidationError as exc:
            return {"error": str(exc)}

        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.TRANSFORM_WRITE,
            )
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.TRANSFORM_WRITE,
            )
            transform = visible_scoped_row_or_none(session, Transform, transform_id)
            if transform is None or transform.project_id != self._project_id:
                return {"error": "Transform not found"}
            wants_cron = (
                "schedule_cron" in update_payload
                and update.schedule_cron != transform.schedule_cron
            )
            wants_auto_rerun = (
                "auto_rerun_on_upstream" in update_payload
                and update.auto_rerun_on_upstream != transform.auto_rerun_on_upstream
            )
            changed = wants_cron or wants_auto_rerun
            if changed:
                # Only fork when something actually changes: a no-op schedule
                # call must not leave a spurious working copy in the branch.
                transform = ensure_working_copy(
                    session,
                    transform,
                    resource_kind=AssetKind.TRANSFORM.value,
                    display_name=transform.display_name,
                    actor_id=self._user_id,
                )
            if wants_cron:
                transform.schedule_cron = update.schedule_cron
            if wants_auto_rerun:
                transform.auto_rerun_on_upstream = bool(update.auto_rerun_on_upstream)
            if changed:
                transform.version = (transform.version or 1) + 1
                session.add(transform)
                session.flush()
                try:
                    snapshot_transform(
                        session,
                        transform.id,
                        label="agent schedule",
                        actor_id=self._user_id,
                    )
                except TransformSnapshotError:
                    logger.exception("failed to capture agent schedule snapshot %s", transform.id)
                    session.rollback()
                    return {"error": "snapshot failed"}
                publish_and_persist(
                    session,
                    build_domain_event(
                        verb="transform.agent_schedule",
                        asset_kind=AssetKind.TRANSFORM.value,
                        asset_id=transform.id,
                        project_id=self._project_id,
                        actor_id=self._user_id,
                        payload={
                            "schedule_cron": transform.schedule_cron,
                            "auto_rerun_on_upstream": transform.auto_rerun_on_upstream,
                        },
                    ),
                )
                session.commit()
                session.refresh(transform)
            return {
                "render_hint": "transform_schedule",
                "transform": {
                    "id": str(transform.id),
                    "display_name": transform.display_name,
                    "kind": transform.kind,
                    "version": transform.version,
                },
                "schedule_cron": transform.schedule_cron,
                "auto_rerun_on_upstream": transform.auto_rerun_on_upstream,
                "changed": changed,
            }

    def _run(self, tool_input: dict) -> dict[str, Any]:
        # Late import to avoid pulling the executor into module load
        # (it depends on sqlparse, sqlalchemy text, and per-kind
        # subprocess wiring).
        from backend.core.transforms.execution.python import execute_python_transform
        from backend.core.transforms.sql.executor import execute_sql_transform

        transform_id = self._resolve_transform_id(tool_input)
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.TRANSFORM_WRITE,
            )
            verify_project_irb_active(
                session,
                self._project_id,
                operation=ProjectPolicyOperation.TRANSFORM_WRITE,
            )
            transform = session.get(Transform, transform_id)
            if transform is None or transform.project_id != self._project_id:
                return {"error": "Transform not found"}
            try:
                if transform.kind == TransformKind.SQL.value:
                    result = execute_sql_transform(session, transform)
                elif transform.kind == TransformKind.PYTHON.value:
                    result = execute_python_transform(session, transform)
                else:
                    return {"error": f"Unsupported transform kind: {transform.kind}"}
                session.commit()
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                logger.exception("Transform run failed: id=%s", transform_id)
                return {"error": f"Transform run failed: {exc}"}

            session.refresh(transform)
            warnings = _source_warnings(transform)
            return {
                "render_hint": "transform_run_result",
                **({"warnings": warnings} if warnings else {}),
                "transform": {
                    "id": str(transform.id),
                    "display_name": transform.display_name,
                },
                "row_count": result.row_count,
                "pg_table_name": result.pg_table_name,
                "output_datatable_id": str(result.output_datatable_id),
            }

    def _list_versions(self, tool_input: dict) -> dict[str, Any]:
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.TRANSFORM_READ,
            )
            transform = self._load_transform_in_session(session, tool_input)
            rows = session.scalars(
                select(AssetVersion)
                .where(
                    AssetVersion.asset_kind == AssetKind.TRANSFORM.value,
                    AssetVersion.asset_id == transform.id,
                )
                .order_by(col(AssetVersion.version_number).desc())
                .limit(100)
            ).all()
            return {
                "render_hint": "transform_versions",
                "transform": {
                    "id": str(transform.id),
                    "display_name": transform.display_name,
                },
                "versions": [
                    {
                        "id": str(row.id),
                        "version_number": row.version_number,
                        "label": row.label,
                        "created_at": row.created_at.isoformat(),
                    }
                    for row in rows
                ],
            }

    def _read_version(self, tool_input: dict) -> dict[str, Any]:
        raw_version_id = tool_input.get("version_id")
        if not raw_version_id:
            return {"error": "version_id is required"}
        try:
            version_id = uuid.UUID(str(raw_version_id))
        except ValueError:
            return {"error": "version_id is not a valid UUID"}
        with self._session_factory() as session:
            verify_project_export_controls(
                session,
                self._project_id,
                self._user,
                operation=ProjectPolicyOperation.TRANSFORM_READ,
            )
            version = session.get(AssetVersion, version_id)
            if version is None or version.asset_kind != AssetKind.TRANSFORM.value:
                return {"error": "Transform version not found"}
            transform = session.get(Transform, version.asset_id)
            if transform is None or transform.project_id != self._project_id:
                # Cross-project version_id collapses to the same
                # 'not found' (anti-enumeration).
                return {"error": "Transform version not found"}
            snapshot = version.snapshot or {}
            return {
                "render_hint": "transform_version_source",
                "transform": {
                    "id": str(transform.id),
                    "display_name": transform.display_name,
                },
                "version": {
                    "id": str(version.id),
                    "version_number": version.version_number,
                    "label": version.label,
                    "created_at": version.created_at.isoformat(),
                },
                "source_code": snapshot.get("source_code") or "",
            }

    # ----- Result shape ----------------------------------------------

    @staticmethod
    def _workspace_result(transform: Transform, *, action: str) -> dict[str, Any]:
        """Mirrors DocumentWorkspaceControlTool's open command shape.

        Frontend's WorkspacePanel sees ``open_workspace="transform"``
        and switches the workspace pane to the TransformWorkspace
        component, which mounts the embedded TransformEditor with
        ``workspace_id`` from initialData.
        """
        command: dict[str, Any] = {
            "open_workspace": "transform",
            "workspace_id": str(transform.id),
            "action": action,
        }
        warnings = _source_warnings(transform)
        return {
            "render_hint": "transform_command",
            **({"warnings": warnings} if warnings else {}),
            "command": command,
            "transform": {
                "id": str(transform.id),
                "display_name": transform.display_name,
                "kind": transform.kind,
                "version": transform.version,
                "inputs": transform.inputs or [],
            },
        }

    # Read actions taken from this tool's own dispatch, not guessed.
    _READ_ACTIONS = frozenset(["get_run", "list", "list_versions", "read_source", "read_version"])

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        action = str(tool_input.get("action") or "").strip()
        if action in self._READ_ACTIONS:
            return permissions.READ
        # Gated, but deliberately ``unclassified`` rather than a named write
        # kind. A named kind also obliges the provenance contract in the loop,
        # and these tools do not emit lineage markers -- naming them turned
        # every call into a hard rejection. Classifying them properly means
        # teaching them provenance first; until then they prompt, which is
        # the protection that was actually wanted.
        return permissions.UNCLASSIFIED

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return control_preview(
            tool_input,
            workspace_kind="transform_workspace",
            mutation_kind=self.mutation_kind(tool_input),
            irreversible_actions=("delete_workspace",),
        )
