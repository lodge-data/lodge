"""Shared helpers for managed-pipeline admin route modules."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlmodel import select

from backend.api.deps import verify_project_access
from backend.api.managed_pipelines.contracts import (
    DownstreamSweepStatusRead,
    ManagedPipelineGraphResponse,
    ManagedPipelineRunPreviewResponse,
)
from backend.api.managed_pipelines.run_redaction import (
    ACCESS_REFRESHING,
    INPUTS_NOT_READABLE,
    _run_read_refused,
    _run_read_with_unverified_steps,
)
from backend.api.managed_pipelines.run_redaction import (
    _run_events_read as _run_events_read,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.pipelines import (
    ManagedPipelineBackfill,
    ManagedPipelineBackfillRead,
    ManagedPipelineBackfillStatus,
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionRead,
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeRead,
    ManagedPipelineNodeSpec,
    ManagedPipelineRun,
    ManagedPipelineRunNodeRead,
    ManagedPipelineRunRead,
    ManagedPipelineTriggerRead,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
    definition_to_parts,
    get_pipeline_definition,
    run_nodes_for_run,
)
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineEditorRequiredError,
    ManagedPipelinePermissionError,
    ManagedPipelineSnapshotRefused,
)
from backend.modules.managed_pipelines.freshness import DownstreamSweepStatus
from backend.modules.permissions.data_access.record_admission import visible_ids


def _sweep_to_read(sweep: DownstreamSweepStatus) -> DownstreamSweepStatusRead:
    return DownstreamSweepStatusRead(
        sweep_id=sweep.sweep_id,
        label=sweep.label,
        applicable=sweep.applicable,
        status=sweep.status.value,
        reason=sweep.reason,
        last_run_at=sweep.last_run_at,
        next_run_at=sweep.next_run_at,
        events_behind=sweep.events_behind,
    )


def _to_http_error(exc: Exception) -> HTTPException:
    # Before the not-found branch: an editor denial is a not-found subclass.
    if isinstance(exc, ManagedPipelineEditorRequiredError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, ManagedPipelineNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ManagedPipelineConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, ManagedPipelinePermissionError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, ManagedPipelineValidationError):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="pipeline error")


def _definition_read(
    session, definition: ManagedPipelineDefinition
) -> ManagedPipelineDefinitionRead:
    nodes, triggers = definition_to_parts(session, definition)
    return ManagedPipelineDefinitionRead.model_validate(definition).model_copy(
        update={
            "nodes": [ManagedPipelineNodeRead.model_validate(node) for node in nodes],
            "triggers": [
                ManagedPipelineTriggerRead.model_validate(trigger) for trigger in triggers
            ],
        }
    )


def _definition_trigger_specs(
    session,
    definition: ManagedPipelineDefinition,
) -> list[ManagedPipelineTriggerSpec]:
    _nodes, triggers = definition_to_parts(session, definition)
    return [
        ManagedPipelineTriggerSpec(
            trigger_key=trigger.trigger_key,
            trigger_type=trigger.trigger_type,
            display_name=trigger.display_name,
            config=trigger.config,
            enabled=trigger.enabled,
            next_fire_at=trigger.next_fire_at,
        )
        for trigger in triggers
    ]


def _definition_node_specs_with_config(
    session,
    definition: ManagedPipelineDefinition,
    *,
    node_key: str,
    expected_node_type: str,
    display_name: str,
    config_updates: dict[str, Any],
    enabled: bool = True,
) -> list[ManagedPipelineNodeSpec]:
    nodes, _triggers = definition_to_parts(session, definition)
    found = False
    specs: list[ManagedPipelineNodeSpec] = []
    for node in nodes:
        config = dict(node.config or {})
        node_enabled = node.enabled
        node_display_name = node.display_name
        if node.node_key == node_key:
            if node.node_type != expected_node_type:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"node {node_key!r} is not a {expected_node_type} node",
                )
            _assert_node_concrete_config_matches(
                node_key=node_key,
                expected_node_type=expected_node_type,
                current_config=config,
                updates=config_updates,
            )
            config.update(config_updates)
            node_enabled = enabled
            node_display_name = display_name
            found = True
        specs.append(
            ManagedPipelineNodeSpec(
                node_key=node.node_key,
                node_type=node.node_type,
                display_name=node_display_name,
                config=config,
                dependencies=[
                    ManagedPipelineDependencySpec.model_validate(dep) for dep in node.dependencies
                ],
                position=node.position,
                enabled=node_enabled,
            )
        )
    if not found:
        raise HTTPException(status_code=404, detail=f"node {node_key!r} not found")
    return specs


def _assert_node_concrete_config_matches(
    *,
    node_key: str,
    expected_node_type: str,
    current_config: dict[str, Any],
    updates: dict[str, Any],
) -> None:
    if expected_node_type == "connector_sync":
        _assert_same_config_value(
            node_key=node_key,
            label="connector_type",
            existing=current_config.get("connector_type"),
            incoming=updates.get("connector_type"),
        )
    if expected_node_type == "transform_run":
        _assert_same_config_value(
            node_key=node_key,
            label="transform_kind",
            existing=current_config.get("transform_kind"),
            incoming=updates.get("transform_kind"),
        )
        _assert_same_config_value(
            node_key=node_key,
            label="operation_kind",
            existing=current_config.get("operation_kind"),
            incoming=updates.get("operation_kind"),
        )


def _assert_same_config_value(
    *,
    node_key: str,
    label: str,
    existing: Any,
    incoming: Any,
) -> None:
    if not isinstance(existing, str) or not existing.strip():
        return
    if not isinstance(incoming, str) or not incoming.strip():
        return
    if existing == incoming:
        return
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=f"node {node_key!r} expects {label}={existing!r}, not {incoming!r}",
    )


def _run_read(session, run, *, include_unavailable: bool = False) -> ManagedPipelineRunRead:
    nodes = run_nodes_for_run(session, run.id)
    from backend.modules.managed_pipelines.runtime.snapshot_access import (
        has_saved_node_state,
        live_reference,
        node_input_reference,
        require_live_references,
        require_snapshot_references,
        requires_snapshot,
        snapshot_reference,
    )

    unverified = []
    # One verification for the whole run: steps share ancestors and sources,
    # and checking each receipt alone repeated them per step.
    references: list[dict] = []
    try:
        # A refused statement aborts the transaction; the savepoint keeps the
        # session usable for the refusal reason and the next run in a list.
        with session.begin_nested():
            live = []
            for node in nodes:
                if has_saved_node_state(node):
                    reference = node_input_reference(session, node)
                    if reference is None:
                        # A dispatch that failed before its input receipt committed
                        # keeps status, but its saved state is withheld below.
                        unverified.append(node)
                    else:
                        references.append(reference)
                for asset in node.output_assets or []:
                    if not requires_snapshot(asset):
                        continue
                    target = live_reference(asset)
                    if target is not None:
                        live.append(target)
                    else:
                        references.append(snapshot_reference(node, asset))
            require_snapshot_references(session, run.project_id, references, operation="read")
            require_live_references(session, run.project_id, live, operation="read")
            by_id = {str(node.id): node for node in nodes}
            from backend.modules.managed_pipelines.runs.finalization import (
                stamp_run_node_locator_fields,
            )

            for asset in run.output_assets or []:
                if not requires_snapshot(asset):
                    continue
                source_node = by_id.get(str(asset.get("run_node_id")))
                index = asset.get("output_index")
                if (
                    source_node is None
                    or not isinstance(index, int)
                    or index < 0
                    or index >= len(source_node.output_assets or [])
                    or asset
                    != {
                        **stamp_run_node_locator_fields(
                            source_node.output_assets[index], source_node
                        ),
                        "output_index": index,
                    }
                ):
                    raise ManagedPipelineValidationError(
                        "Saved pipeline aggregate does not match its verified output"
                    )
    except ManagedPipelineValidationError as exc:
        if not include_unavailable:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return _run_read_refused(run, nodes, _refusal_reason(session, run, nodes, references, exc))
    if not unverified:
        return ManagedPipelineRunRead.model_validate(run).model_copy(
            update={"nodes": [ManagedPipelineRunNodeRead.model_validate(node) for node in nodes]}
        )
    return _run_read_with_unverified_steps(run, nodes, {node.id for node in unverified})


def _refusal_reason(session, run, nodes, references, exc) -> str:
    """Tell a reader whether withheld content returns on its own.

    A record hold refuses a table's content while the table is classified; the
    run's details return when that finishes. The tables
    checked are the ones the dispatcher waits on: the run's inputs and outputs.
    Any other refusal, or a run that fails verification, means this reader
    cannot read what the run saved.
    """
    from backend.modules.permissions.data_access.record_holds import (
        classification_still_applying,
        datatable_ids,
        table_held,
    )

    if classification_still_applying(exc):
        return ACCESS_REFRESHING
    if not isinstance(exc, ManagedPipelineSnapshotRefused):
        return INPUTS_NOT_READABLE

    outputs = [asset for node in nodes for asset in node.output_assets or []]
    tables = datatable_ids([*references, *outputs])
    if tables and table_held(session, tables):
        return ACCESS_REFRESHING
    return INPUTS_NOT_READABLE


def _graph_read(graph) -> ManagedPipelineGraphResponse:
    return ManagedPipelineGraphResponse.model_validate(graph.__dict__)


def _preview_read(preview) -> ManagedPipelineRunPreviewResponse:
    return ManagedPipelineRunPreviewResponse.model_validate(preview.__dict__)


def _backfill_status_from_run(status_value: str) -> str:
    if status_value == "succeeded":
        return ManagedPipelineBackfillStatus.SUCCEEDED.value
    if status_value == "failed":
        return ManagedPipelineBackfillStatus.FAILED.value
    if status_value == "blocked":
        return ManagedPipelineBackfillStatus.BLOCKED.value
    if status_value == "cancelled":
        return ManagedPipelineBackfillStatus.CANCELLED.value
    return ManagedPipelineBackfillStatus.RUNNING.value


def _backfill_window_compare_value(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _backfill_read(session, backfill: ManagedPipelineBackfill) -> ManagedPipelineBackfillRead:
    status_value = backfill.status
    if backfill.run_id is not None:
        run = session.get(ManagedPipelineRun, backfill.run_id)
        if run is not None:
            status_value = _backfill_status_from_run(run.status)
    return ManagedPipelineBackfillRead.model_validate(backfill).model_copy(
        update={"status": status_value}
    )


def _sync_backfills_for_run(session, run: ManagedPipelineRun) -> None:
    rows = session.exec(
        select(ManagedPipelineBackfill).where(ManagedPipelineBackfill.run_id == run.id)
    ).all()
    next_status = _backfill_status_from_run(run.status)
    for row in rows:
        if row.status != next_status:
            row.status = next_status
            session.add(row)


def _load_definition_project(session, definition_id: uuid.UUID, user: AuthUser):
    definition = visible_scoped_row_or_none(
        session,
        ManagedPipelineDefinition,
        definition_id,
    )
    if definition is None:
        raise HTTPException(status_code=404, detail="pipeline definition not found")
    project = verify_project_access(
        session,
        definition.project_id,
        user,
        capability="pipeline.read",
    )
    _verify_definition_audience(session, project, definition.id, user)
    try:
        return project, get_pipeline_definition(
            session,
            project=project,
            definition_id=definition_id,
        )
    except ManagedPipelineNotFoundError as exc:
        raise _to_http_error(exc) from exc


def _verify_definition_audience(
    session,
    project: Project,
    definition_id: uuid.UUID,
    user: AuthUser,
) -> None:
    """404 unless the caller's governed connection can read the pipeline definition.

    A definition's audience is its access tuple (scope keys on the asset or its
    folder), enforced by row-level security. ``user`` is the authenticated
    caller whose principal the session already carries.
    """
    if definition_id not in visible_ids(
        session, project.id, AssetKind.WORKFLOW_AUTOMATION, [definition_id]
    ):
        raise HTTPException(status_code=404, detail="pipeline definition not found")


def _filter_definition_audience(
    session,
    project: Project,
    definitions: list[ManagedPipelineDefinition],
    user: AuthUser,
) -> list[ManagedPipelineDefinition]:
    """The definitions the caller can read, in order, from one policed statement."""
    readable = visible_ids(
        session,
        project.id,
        AssetKind.WORKFLOW_AUTOMATION,
        [definition.id for definition in definitions],
    )
    return [definition for definition in definitions if definition.id in readable]


def _load_run_project(session, run_id: uuid.UUID, user: AuthUser):
    run = session.get(ManagedPipelineRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="pipeline run not found")
    project = verify_project_access(session, run.project_id, user, capability="pipeline.read")
    _verify_definition_audience(session, project, run.definition_id, user)
    return project, run


def _filter_run_audience(
    session,
    project: Project,
    runs: list[ManagedPipelineRun],
    user: AuthUser,
) -> list[ManagedPipelineRun]:
    """The runs whose pipeline definition the caller can read."""
    readable = visible_ids(
        session,
        project.id,
        AssetKind.WORKFLOW_AUTOMATION,
        [run.definition_id for run in runs],
    )
    return [run for run in runs if run.definition_id in readable]
