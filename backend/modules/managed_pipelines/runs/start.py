"""Managed-pipeline run creation contract."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.definitions.snapshots as _definition_snapshots
import backend.modules.managed_pipelines.events as _events
import backend.modules.managed_pipelines.runs.state as _run_state
import backend.modules.managed_pipelines.runtime.connector as _connector_runtime
from backend.config import settings
from backend.core.agent.workflow_automation.function_source_policy import (
    is_default_approved_package,
    package_requirement_identity,
    package_requirement_label,
    validate_function_import_roots,
    validate_function_package_requirements,
    validate_transform_only_function_source,
)
from backend.models.automation import Function, FunctionPackageAccessRequest
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import (
    ManagedPipelineRunEventKind,
    ManagedPipelineRunStatus,
    ManagedPipelineTriggerType,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.agent_task_readiness import (
    ensure_agent_task_nodes_ready,
)
from backend.modules.managed_pipelines.dispatch.contracts import (
    FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID,
    FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID,
)
from backend.modules.managed_pipelines.function_settings import validate_function_settings
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs.execution_helpers import (
    lock_pipeline_definition_for_run_writes,
)
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
    create_pipeline_run_record,
    get_pipeline_definition,
    run_nodes_for_run,
)

AdvancePipelineRun = Callable[..., ManagedPipelineRun]


def start_pipeline_run(
    session: Session,
    *,
    project: Project,
    definition_id: uuid.UUID,
    trigger_reason: str,
    advance_pipeline_run_fn: AdvancePipelineRun,
    actor_id: Optional[uuid.UUID] = None,
    service_identity: Optional[str] = None,
    trigger_id: Optional[uuid.UUID] = None,
    project_branch_id: Optional[uuid.UUID] = None,
    run_key: Optional[str] = None,
    input_fingerprints: Optional[dict[str, Any]] = None,
    target_node_keys: Optional[list[str]] = None,
    start_node_keys: Optional[list[str]] = None,
    include_downstream: bool = False,
    advance_immediately: bool = True,
    now: Optional[datetime] = None,
) -> ManagedPipelineRun:
    now = now or _utcnow()
    # Starting a run inserts run_nodes, which FK-lock the definition's node
    # rows. Those rows are shared with any concurrently advancing run of the
    # same workflow, so without this the two transactions can grab them in
    # opposite orders and deadlock ("Run failed to start: deadlock
    # detected ... while locking tuple in managed_pipeline_nodes").
    lock_pipeline_definition_for_run_writes(session, definition_id=definition_id)
    definition = get_pipeline_definition(session, project=project, definition_id=definition_id)
    # Unconditional: an archived definition must not run on a branch either.
    _ensure_runnable(definition)
    # One graph walk shared by both readiness gates: definition_nodes_by_key
    # re-reads and deserializes the version snapshot on every call, and run
    # start is a hot path.
    nodes_by_key = _definition_snapshots.definition_nodes_by_key(
        session,
        definition,
        definition.active_version,
    )
    _ensure_function_nodes_ready(
        session,
        project=project,
        definition=definition,
        nodes_by_key=nodes_by_key,
    )
    # Fail here, by task name, instead of mid-run at the agent node where
    # the operator gets nothing actionable.
    ensure_agent_task_nodes_ready(
        session,
        definition=definition,
        nodes_by_key=nodes_by_key,
    )
    if trigger_reason == ManagedPipelineTriggerType.STREAM.value:
        _ensure_stream_capacity(session, project_id=project.id)
    if run_key is None:
        run_key = f"{definition.id}:{trigger_reason}:{uuid.uuid4()}"
    next_input_fingerprints = dict(input_fingerprints or {})
    if project_branch_id is not None:
        next_input_fingerprints["project_branch_id"] = str(project_branch_id)
    run = create_pipeline_run_record(
        session,
        definition=definition,
        run_key=run_key,
        trigger_reason=trigger_reason,
        actor_id=actor_id,
        service_identity=service_identity,
        trigger_id=trigger_id,
        project_branch_id=project_branch_id,
        input_fingerprints=next_input_fingerprints,
        target_node_keys=target_node_keys or [],
        start_node_keys=start_node_keys or [],
        include_downstream=include_downstream,
    )
    session.flush()
    _events.emit_run_event(
        session,
        run,
        kind=ManagedPipelineRunEventKind.RUN_STARTED.value,
        payload={
            "trigger_reason": trigger_reason,
            "definition_version": run.definition_version,
            "service_identity": service_identity,
        },
        now=now,
    )
    completed_connector_id = (input_fingerprints or {}).get(FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID)
    completed_job_id = (input_fingerprints or {}).get(FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID)
    if completed_connector_id and completed_job_id:
        # Snapshot before the connector-completion path flips some connector_sync
        # nodes so the subsequent diff emits node.* events for those flips.
        completed_before = _run_state.status_snapshot(_run_nodes_by_key(session, run))
        _connector_runtime.mark_completed_connector_nodes(
            session,
            run=run,
            definition_nodes=_definition_snapshots.definition_nodes_by_key(
                session,
                definition,
                run.definition_version,
            ),
            run_nodes=_run_nodes_by_key(session, run),
            connector_id=_coerce_uuid(
                completed_connector_id,
                FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID,
            ),
            job_id=_coerce_uuid(completed_job_id, FINGERPRINT_KEY_COMPLETED_INGESTION_JOB_ID),
            now=now,
        )
        session.flush()
        _events.emit_node_diff_events(
            session,
            run,
            completed_before,
            _run_nodes_by_key(session, run),
            now=now,
        )
    if not advance_immediately:
        return run
    return advance_pipeline_run_fn(
        session,
        project=project,
        run_id=run.id,
        actor_id=actor_id,
        now=now,
    )


def start_or_reuse_stream_run(
    session: Session,
    *,
    project: Project,
    definition_id: uuid.UUID,
    trigger_id: uuid.UUID,
    advance_pipeline_run_fn: AdvancePipelineRun,
    **start_kwargs: Any,
) -> tuple[ManagedPipelineRun, bool]:
    """Return ``(run, created)``: a stream trigger has at most one open run.

    Checked under the definition lock so two concurrent starts cannot both
    miss the open run and insert duplicates.
    """
    lock_pipeline_definition_for_run_writes(session, definition_id=definition_id)
    existing = open_stream_run(session, trigger_id)
    if existing is not None:
        return existing, False
    run = start_pipeline_run(
        session,
        project=project,
        definition_id=definition_id,
        trigger_id=trigger_id,
        trigger_reason=ManagedPipelineTriggerType.STREAM.value,
        advance_pipeline_run_fn=advance_pipeline_run_fn,
        advance_immediately=False,
        **start_kwargs,
    )
    return run, True


def open_stream_run(session: Session, trigger_id: uuid.UUID) -> ManagedPipelineRun | None:
    """The newest pending or running stream run of a trigger on the current branch."""
    return session.exec(
        select(ManagedPipelineRun)
        .where(ManagedPipelineRun.trigger_id == trigger_id)
        .where(ManagedPipelineRun.trigger_reason == ManagedPipelineTriggerType.STREAM.value)
        .where(col(ManagedPipelineRun.status).in_(OPEN_STREAM_RUN_STATUSES))
        .order_by(col(ManagedPipelineRun.created_at).desc())
        .limit(1)
    ).first()


def _ensure_runnable(definition: ManagedPipelineDefinition) -> None:
    """Archived definitions cannot run. Nothing else gates a run.

    ``triggers_enabled`` governs whether *automatic* triggers fire; it is
    deliberately not checked here, so an operator can always run a paused
    automation by hand.
    """
    if definition.archived_at is not None:
        raise ManagedPipelineConflictError("cannot run an archived pipeline definition")


# Matches the partial index ix_managed_pipeline_runs_open_stream_trigger.
OPEN_STREAM_RUN_STATUSES = [
    ManagedPipelineRunStatus.PENDING.value,
    ManagedPipelineRunStatus.RUNNING.value,
]

_OPEN_RUN_STATUSES = [
    ManagedPipelineRunStatus.PENDING.value,
    ManagedPipelineRunStatus.RUNNING.value,
    ManagedPipelineRunStatus.AWAITING_APPROVAL.value,
]


def _ensure_stream_capacity(session: Session, *, project_id: uuid.UUID) -> None:
    global_limit = max(1, settings.managed_pipeline_stream_max_active_global)
    project_limit = max(1, settings.managed_pipeline_stream_max_active_per_project)
    global_active = session.exec(
        select(ManagedPipelineRun.id)
        .where(ManagedPipelineRun.trigger_reason == ManagedPipelineTriggerType.STREAM.value)
        .where(col(ManagedPipelineRun.status).in_(_OPEN_RUN_STATUSES))
        .limit(global_limit)
    ).all()
    if len(global_active) >= global_limit:
        raise ManagedPipelineConflictError(
            f"live stream capacity is full ({global_limit} active streams); "
            "pause a live stream before starting another"
        )
    project_active = session.exec(
        select(ManagedPipelineRun.id)
        .where(ManagedPipelineRun.project_id == project_id)
        .where(ManagedPipelineRun.trigger_reason == ManagedPipelineTriggerType.STREAM.value)
        .where(col(ManagedPipelineRun.status).in_(_OPEN_RUN_STATUSES))
        .limit(project_limit)
    ).all()
    if len(project_active) >= project_limit:
        raise ManagedPipelineConflictError(
            f"project live stream capacity is full ({project_limit} active streams); "
            "pause a live stream before starting another"
        )


def _ensure_function_nodes_ready(
    session: Session,
    *,
    project: Project,
    definition: ManagedPipelineDefinition,
    nodes_by_key: Optional[dict[str, ExecutionNode]] = None,
) -> None:
    if nodes_by_key is None:
        nodes_by_key = _definition_snapshots.definition_nodes_by_key(
            session,
            definition,
            definition.active_version,
        )
    function_nodes: list[tuple[ExecutionNode, uuid.UUID]] = []
    for node in nodes_by_key.values():
        if node.node_type != "function_run":
            continue
        raw = node.config.get("function_id")
        if raw:
            function_nodes.append((node, _coerce_uuid(raw, "function_id")))
    function_ids = {function_id for _node, function_id in function_nodes}
    if not function_ids:
        return
    functions = list(
        session.exec(
            select(Function)
            .where(Function.project_id == project.id)
            .where(Function.tenant_id == project.tenant_id)
            .where(col(Function.id).in_(function_ids))
        ).all()
    )
    functions_by_id = {function.id: function for function in functions}
    for node, function_id in function_nodes:
        function = functions_by_id.get(function_id)
        if function is None:
            raise ManagedPipelineValidationError("function_id references a missing function")
        if function.archived_at is not None:
            raise ManagedPipelineConflictError("function is archived")
        validate_function_settings(function, node.config.get("settings"))
        try:
            validate_transform_only_function_source(function.source_code or "", index=0)
            validate_function_package_requirements(
                function.package_requirements or [],
                index=0,
            )
            validate_function_import_roots(
                function.source_code or "",
                function.package_requirements or [],
                index=0,
            )
        except ValueError as exc:
            raise ManagedPipelineConflictError(str(exc)) from exc
        missing_packages = _missing_package_approvals(
            session,
            project,
            function.package_requirements or [],
        )
        if missing_packages:
            raise ManagedPipelineConflictError(
                "function requires project package approval for: " + ", ".join(missing_packages)
            )


def _missing_package_approvals(
    session: Session,
    project: Project,
    requirements: list[str],
) -> list[str]:
    required_identities = {
        package_requirement_identity(requirement)
        for requirement in requirements
        if requirement and not is_default_approved_package(requirement)
    }
    if not required_identities:
        return []
    package_names = {package_name for package_name, _ in required_identities}
    approved = {
        (request.package_name, request.version_specifier)
        for request in session.exec(
            select(FunctionPackageAccessRequest)
            .where(FunctionPackageAccessRequest.project_id == project.id)
            .where(FunctionPackageAccessRequest.tenant_id == project.tenant_id)
            .where(FunctionPackageAccessRequest.status == "approved")
            .where(col(FunctionPackageAccessRequest.package_name).in_(package_names))
        ).all()
    }
    return [
        package_requirement_label(identity) for identity in sorted(required_identities - approved)
    ]


def _run_nodes_by_key(
    session: Session,
    run: ManagedPipelineRun,
) -> dict[str, ManagedPipelineRunNode]:
    return {node.node_key: node for node in run_nodes_for_run(session, run.id)}


def _coerce_uuid(value: Any, field_name: str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError(f"{field_name} must be a UUID") from exc


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)
