"""Write-heavy transform control actions."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from pydantic import ValidationError
from sqlmodel import select

from backend.core.agent.provenance import emitter_from_invocation
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.models.documents.collab_documents import CollabDocument
from backend.models.projects.projects import get_project_tenant_id
from backend.models.transforms import (
    Transform,
    TransformCreate,
    TransformKind,
    TransformUpdate,
    _validate_python_source,
)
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


def create_transform(controller, tool_input: dict) -> dict[str, Any]:
    """Create a transform definition and optionally open it."""
    display_name = tool_input.get("display_name")
    kind = tool_input.get("kind")
    source = tool_input.get("source") or ""
    if not isinstance(display_name, str):
        return {"error": "display_name is required for create"}
    if not isinstance(kind, str):
        return {"error": "kind is required for create"}
    if not isinstance(source, str):
        return {"error": "source must be a string"}
    inputs = tool_input.get("inputs") or []
    if not isinstance(inputs, list):
        return {"error": "inputs must be an array"}
    payload = {
        "project_id": controller._project_id,
        "display_name": display_name,
        "description": tool_input.get("description"),
        "kind": kind,
        "source_code": source,
        "inputs": inputs,
        "schedule_cron": tool_input.get("schedule_cron"),
        "auto_rerun_on_upstream": tool_input.get("auto_rerun_on_upstream", False),
    }
    try:
        body = TransformCreate(**payload)
    except ValidationError as exc:
        return {"error": str(exc)}

    with controller._session_factory() as session:
        verify_project_export_controls(
            session,
            controller._project_id,
            controller._user,
            operation=ProjectPolicyOperation.TRANSFORM_WRITE,
        )
        verify_project_irb_active(
            session,
            controller._project_id,
            operation=ProjectPolicyOperation.TRANSFORM_WRITE,
        )
        try:
            validate_transform_inputs(
                session,
                project_id=controller._project_id,
                inputs=body.inputs,
            )
        except TransformInputContractError as exc:
            return {"error": str(exc)}
        existing = session.execute(
            select(Transform).where(
                Transform.project_id == controller._project_id,
                Transform.display_name == body.display_name,
            )
        ).first()
        if existing is not None:
            return {
                "error": (
                    f"A transform named {body.display_name!r} already exists in this project."
                )
            }
        transform = Transform(
            id=uuid.uuid4(),
            project_id=controller._project_id,
            tenant_id=get_project_tenant_id(session, controller._project_id),
            display_name=body.display_name,
            description=body.description,
            kind=body.kind,
            source_code=body.source_code,
            inputs=body.inputs,
            schedule_cron=body.schedule_cron,
            auto_rerun_on_upstream=body.auto_rerun_on_upstream,
            created_by=controller._user_id,
        )
        session.add(transform)
        session.flush()
        try:
            snapshot_transform(session, transform.id, label="created", actor_id=controller._user_id)
        except TransformSnapshotError:
            logger.exception(
                "failed to capture agent-created transform snapshot %s",
                transform.id,
            )
            session.rollback()
            return {"error": "snapshot failed"}
        publish_and_persist(
            session,
            build_domain_event(
                verb="transform.agent_create",
                asset_kind=AssetKind.TRANSFORM.value,
                asset_id=transform.id,
                project_id=controller._project_id,
                actor_id=controller._user_id,
                payload={
                    "kind": transform.kind,
                    "source_length": len(transform.source_code or ""),
                    "input_count": len(transform.inputs or []),
                    "scheduled": bool(transform.schedule_cron),
                },
            ),
        )
        session.commit()
        session.refresh(transform)
        result = controller._workspace_result(transform, action="create")
        result["created"] = True
        if tool_input.get("open", True) is False:
            result.pop("command", None)
        return result


def edit_transform_source(controller, tool_input: dict, *, append: bool) -> dict[str, Any]:
    """Write new source code to a transform.

    Three writes happen in one transaction:

    1. ``Transform.source_code`` — the saved source the executor
       runs and the editor seeds from on first open.
    2. ``CollabDocument.materialized_text`` — the textified state
       Hocuspocus's ``onLoadDocument`` seeds from when ydoc_state
       is empty (see services/realtime/src/hooks.js).
    3. ``CollabDocument.ydoc_state = None`` — clears the persisted
       Yjs CRDT state so the next reconnect (or Hocuspocus
       process restart) loads from materialized_text instead of
       replaying the previous operation log. Without this step
       the agent's edit would be invisible to anyone with an
       existing Yjs session.

    Active editor sessions don't see the change live (Hocuspocus
    keeps the in-memory doc until clients disconnect). The tool
    result includes ``force_reload=True`` and the frontend's
    TransformWorkspace bumps a remount key on this action,
    force-reconnecting any pane it owns. Out-of-band editors in
    another tab need a manual reload.

    SQL safety is unchanged: the executor's strict-SELECT
    validator runs at /run time, not at write time.
    """
    new_source = tool_input.get("source")
    if not isinstance(new_source, str):
        return {"error": "source is required (string)"}
    next_inputs = tool_input.get("inputs")
    if next_inputs is not None and not isinstance(next_inputs, list):
        return {"error": "inputs must be an array"}
    transform_id = controller._resolve_transform_id(tool_input)
    with controller._session_factory() as session:
        verify_project_export_controls(
            session,
            controller._project_id,
            controller._user,
            operation=ProjectPolicyOperation.TRANSFORM_WRITE,
        )
        transform = visible_scoped_row_or_none(session, Transform, transform_id)
        if transform is None or transform.project_id != controller._project_id:
            return {"error": "Transform not found"}
        verify_project_irb_active(
            session,
            controller._project_id,
            operation=ProjectPolicyOperation.TRANSFORM_WRITE,
        )

        current_source = transform.source_code or ""
        final_source = current_source + new_source if append else new_source
        try:
            update = TransformUpdate(source_code=final_source)
            if transform.kind == TransformKind.PYTHON.value:
                _validate_python_source(update.source_code or "")
            if next_inputs is not None:
                validated_inputs = TransformUpdate(inputs=next_inputs).inputs or []
                validate_transform_inputs(
                    session,
                    project_id=controller._project_id,
                    inputs=validated_inputs,
                )
                next_inputs = validated_inputs
        except (ValidationError, ValueError) as exc:
            return {"error": str(exc)}
        inputs_changed = next_inputs is not None and next_inputs != (transform.inputs or [])
        if final_source == current_source and not inputs_changed:
            return controller._workspace_result(
                transform,
                action="append_source" if append else "replace_source",
            )
        # Fork before the provenance write so the operation, the source edit,
        # the snapshot, and the collab reset all name the same row. Editing a
        # Main-owned transform from a branch is otherwise refused at flush.
        transform = ensure_working_copy(
            session,
            transform,
            resource_kind=AssetKind.TRANSFORM.value,
            display_name=transform.display_name,
            actor_id=controller._user_id,
        )
        record_asset_state_write(
            session,
            target_kind=AssetKind.TRANSFORM,
            target_id=transform.id,
            project_id=transform.project_id,
            tenant_id=transform.tenant_id,
            actor_id=controller._user_id,
            operation_type="agent_edit",
            tool_name="transform_control.edit_source",
            unit_key="asset:whole",
            locator={},
            emitter=emitter_from_invocation(
                controller._invocation_context, fallback_user_id=controller._user_id
            ),
        )
        transform.source_code = final_source
        if next_inputs is not None:
            transform.inputs = next_inputs
        transform.version = (transform.version or 1) + 1
        session.add(transform)

        # Reset the live collab document so the next reconnect
        # seeds from the new source. Injecting a Yjs update
        # mid-flight would need a Yjs CRDT encoder in Python or
        # a round-trip to the Node realtime worker, neither of
        # which exists yet.
        collab = session.scalars(
            select(CollabDocument).where(
                CollabDocument.asset_kind == AssetKind.TRANSFORM.value,
                CollabDocument.asset_id == transform.id,
                CollabDocument.doc_key == "source_code",
            )
        ).first()
        if collab is not None:
            collab.materialized_text = final_source
            collab.ydoc_state = None
            session.add(collab)

        publish_and_persist(
            session,
            build_domain_event(
                verb="transform.agent_edit",
                asset_kind=AssetKind.TRANSFORM.value,
                asset_id=transform.id,
                project_id=controller._project_id,
                actor_id=controller._user_id,
                payload={
                    "mode": "append" if append else "replace",
                    "new_length": len(final_source),
                    "input_count": len(transform.inputs or []),
                },
            ),
        )
        try:
            snapshot_transform(
                session,
                transform.id,
                label="agent edit",
                actor_id=controller._user_id,
            )
        except TransformSnapshotError:
            logger.exception(
                "failed to capture agent edit snapshot for transform %s",
                transform.id,
            )
            session.rollback()
            return {"error": "snapshot failed"}
        session.commit()
        session.refresh(transform)
        result = controller._workspace_result(
            transform,
            action="append_source" if append else "replace_source",
        )
        # Force the frontend pane to remount its Yjs session.
        # TransformWorkspace reads ``force_reload`` and bumps the
        # editor's React key when set.
        result["command"]["force_reload"] = True
        return result
