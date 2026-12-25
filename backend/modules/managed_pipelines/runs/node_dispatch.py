"""Node-type dispatch table for a single ready run node."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlmodel import Session

import backend.modules.managed_pipelines.agent_task_runtime as _agent_task_runtime
import backend.modules.managed_pipelines.apply_mapping_runtime as _apply_mapping_runtime
import backend.modules.managed_pipelines.datatable_materialization_runtime as _datatable_materialization_runtime  # noqa: E501
import backend.modules.managed_pipelines.enrichment_runtime as _enrichment_runtime
import backend.modules.managed_pipelines.function_runtime as _function_runtime
import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.model_runtime as _model_runtime
import backend.modules.managed_pipelines.model_training_runtime as _model_training_runtime
import backend.modules.managed_pipelines.node_fixtures as _node_fixtures
import backend.modules.managed_pipelines.ontology_operation_runtime as _ontology_operation_runtime
import backend.modules.managed_pipelines.property_writeback_runtime as _property_writeback_runtime
import backend.modules.managed_pipelines.runs.state as _run_state
import backend.modules.managed_pipelines.runtime.connector as _connector_runtime
import backend.modules.managed_pipelines.runtime.writeback as _writeback_runtime
import backend.modules.managed_pipelines.stream_analytics_runtime as _stream_analytics_runtime
import backend.modules.managed_pipelines.video_markers_runtime as _video_markers_runtime
from backend.models.pipelines.enums import ManagedPipelineNodeType, ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.library.destinations import step_destination
from backend.modules.managed_pipelines.service import ManagedPipelineConflictError
from backend.modules.managed_pipelines.trigger_bindings import (
    resolve_trigger_bindings,
    resolve_upstream_bindings,
    trigger_binding_paths,
)

_EXECUTABLE_NODE_TYPES = {
    ManagedPipelineNodeType.CONNECTOR_SYNC.value,
    ManagedPipelineNodeType.TRANSFORM_RUN.value,
    ManagedPipelineNodeType.FUNCTION_RUN.value,
    ManagedPipelineNodeType.ONTOLOGY_QUERY.value,
    ManagedPipelineNodeType.AGENT_RUN.value,
    ManagedPipelineNodeType.STREAM_ANALYTICS.value,
    ManagedPipelineNodeType.GEOCODE.value,
    ManagedPipelineNodeType.WEB_ENRICH.value,
    ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value,
    ManagedPipelineNodeType.NOTIFICATION.value,
    ManagedPipelineNodeType.EXTERNAL_WEBHOOK.value,
    ManagedPipelineNodeType.CONNECTOR_WRITE.value,
    ManagedPipelineNodeType.MODEL_PREDICT.value,
    ManagedPipelineNodeType.MODEL_TRAIN.value,
    ManagedPipelineNodeType.PROPERTY_WRITEBACK.value,
    ManagedPipelineNodeType.VIDEO_ANNOTATIONS.value,
}


def _dispatch_ready_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    ordered_nodes: list[_execution_graph.ExecutionNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    if not definition_node.enabled:
        _run_state.mark_node_skipped(run_node, now=now, reason="definition node is disabled")
        session.add(run_node)
        return
    if definition_node.node_type not in _EXECUTABLE_NODE_TYPES:
        raise ManagedPipelineConflictError(
            f"node type {definition_node.node_type!r} is not executable in this slice"
        )
    # Resolve $trigger / $upstream bindings against this run before the node
    # config reaches any runtime. The run carries the trigger payload in its
    # input fingerprints; upstream values come from completed run nodes.
    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ManagedPipelineConflictError("pipeline run no longer exists")
    from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_node_inputs

    definition_node = _resolved_definition_node(session, project, run, definition_node, run_nodes)
    snapshot_context: dict[str, Any] = {
        "project": project,
        "definition_node": definition_node,
        "run_node": run_node,
        "run_nodes": run_nodes,
    }
    seal_node_inputs(session, **snapshot_context)
    # A scenario may mock this node's output instead of executing it, so the
    # rest of the chain can be tested without paying for a slow agent_run,
    # without setting up durable state a query step would read, and without
    # firing real outward effects. Only consulted for a run started from a
    # test scenario -- for a live or manual run there are no mocks and this
    # is a no-op.
    if _node_fixtures.apply_node_fixture(
        session,
        project=project,
        run=run,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes=run_nodes,
        ordered_nodes=ordered_nodes,
        now=now,
    ):
        _seal_or_hold(session, snapshot_context)
        return
    from backend.modules.managed_pipelines.connections import check_node_connection

    check_node_connection(
        session,
        project=project,
        node=definition_node,
        actor_id=actor_id,
        run=run,
        run_node=run_node,
    )
    # New outputs land in the step's own folder, else the pipeline's.
    with step_destination(session, project.id, run.definition_id, definition_node.node_key):
        _dispatch_ready_node_by_type(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            ordered_nodes=ordered_nodes,
            actor_id=actor_id,
            now=now,
        )
    _seal_or_hold(session, snapshot_context)


def _seal_or_hold(session: Session, snapshot_context: dict[str, Any]) -> None:
    """Seal a dispatched step's outputs, or hold it while project access updates.

    The step's own work is kept either way; only a partial seal is undone.
    """
    from backend.modules.managed_pipelines.errors import (
        ManagedPipelineAccessRefreshing,
        ManagedPipelineSealRefused,
    )
    from backend.modules.managed_pipelines.runs.access_wait import hold_for_access
    from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_node_outputs

    savepoint = session.begin_nested()
    try:
        seal_node_outputs(session, **snapshot_context)
    # This seal shares the transaction of the write it seals. That write's own
    # pending reclassification (a record hold or a dependent scan it just
    # queued) refuses the read until it commits and the access worker applies
    # it, and this transaction cannot see that as "refreshing". Hold the step;
    # ``seal_reconciled_outputs`` seals it on a later advance, where a refusal
    # fails the step for real.
    except (ManagedPipelineAccessRefreshing, ManagedPipelineSealRefused):
        savepoint.rollback()
        run_node = snapshot_context["run_node"]
        hold_for_access(run_node)
        session.add(run_node)
    else:
        savepoint.commit()


def _resolved_definition_node(
    session: Session,
    project: Project,
    run: ManagedPipelineRun,
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> _execution_graph.ExecutionNode:
    if trigger_binding_paths(definition_node.config):
        definition_node = resolve_trigger_bindings(definition_node, run.input_fingerprints or {})
    return resolve_upstream_bindings(
        definition_node,
        run_nodes,
        session=session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )


def seal_reconciled_outputs(
    session: Session,
    *,
    project: Project,
    run: ManagedPipelineRun,
    definition_nodes: dict[str, _execution_graph.ExecutionNode],
    run_nodes: dict[str, ManagedPipelineRunNode],
    now: datetime,
) -> None:
    """Seal outputs of steps that finished outside their own dispatch.

    A connector sync, model run or table build can complete after its dispatch
    returned: the advance reconciles it from the job it started, or a
    connector-completion trigger applies the finished job when the run starts.
    Those outputs never reached the seal at the end of a dispatch, so they are
    sealed here, before any downstream step reads them. A step whose outputs
    cannot be sealed fails instead of handing on content without evidence,
    except while project access is still updating: that step is held open and
    sealed on a later advance.
    """
    from backend.modules.managed_pipelines.errors import (
        ManagedPipelineAccessRefreshing,
        ManagedPipelineValidationError,
    )
    from backend.modules.managed_pipelines.runs.access_wait import hold_for_access
    from backend.modules.managed_pipelines.runtime.snapshot_access import requires_snapshot
    from backend.modules.managed_pipelines.runtime.snapshot_capture import (
        has_unsealed_outputs,
        seal_node_outputs,
    )

    for node_key, run_node in run_nodes.items():
        if run_node.status != "succeeded" or not has_unsealed_outputs(run_node):
            continue
        definition_node = definition_nodes.get(node_key)
        savepoint = session.begin_nested()
        try:
            if definition_node is None:
                raise ManagedPipelineValidationError("An outbound input step is unavailable")
            seal_node_outputs(
                session,
                project=project,
                definition_node=_resolved_definition_node(
                    session, project, run, definition_node, run_nodes
                ),
                run_node=run_node,
                run_nodes=run_nodes,
            )
        except ManagedPipelineAccessRefreshing:
            savepoint.rollback()
            hold_for_access(run_node)
            session.add(run_node)
        except ManagedPipelineValidationError as exc:
            savepoint.rollback()
            _run_state.mark_node_failed(
                run_node,
                now=now,
                message=str(exc),
                kind=type(exc).__name__,
                where=f"node_key={node_key}",
            )
            # Keep control records (the sync job) but withhold content refs
            # that never received evidence.
            run_node.output_assets = [
                asset
                for asset in run_node.output_assets or []
                if not (isinstance(asset, dict) and requires_snapshot(asset))
            ]
            session.add(run_node)
        else:
            savepoint.commit()


def seal_engine_skips(
    session: Session,
    *,
    project: Project,
    run_nodes: dict[str, ManagedPipelineRunNode],
    previous_statuses: dict[str, str],
) -> None:
    """Give every step skipped during this advance its (empty) input receipt.

    Readers require an input receipt before showing a step's saved state, and a
    step skipped for a dependency, a disabled definition or a coalesced sync
    never reached ``seal_node_inputs``.
    """
    from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_unread_inputs

    skipped = ManagedPipelineRunStatus.SKIPPED.value
    for node_key, run_node in run_nodes.items():
        if run_node.status == skipped and previous_statuses.get(node_key) != skipped:
            seal_unread_inputs(session, project=project, run_node=run_node)


def _dispatch_ready_node_by_type(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    ordered_nodes: list[_execution_graph.ExecutionNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    if definition_node.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value:
        _connector_runtime.dispatch_connector_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type == ManagedPipelineNodeType.TRANSFORM_RUN.value:
        # Deferred import: ``_dispatch_transform_node``/``_execute_transform``
        # live in ``runs.execution`` and are mock-patched there by tests via
        # their fully-qualified module path, so they stay in that module; this
        # module is imported by ``runs.execution`` itself, so the import must
        # be resolved at call time to avoid a circular import at load time.
        import backend.modules.managed_pipelines.runs.execution as _execution

        _execution._dispatch_transform_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type == ManagedPipelineNodeType.FUNCTION_RUN.value:
        _function_runtime.dispatch_function_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type == ManagedPipelineNodeType.MODEL_PREDICT.value:
        _model_runtime.dispatch_model_predict_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type == ManagedPipelineNodeType.MODEL_TRAIN.value:
        _model_training_runtime.dispatch_model_train_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type in {
        ManagedPipelineNodeType.ONTOLOGY_QUERY.value,
    }:
        _ontology_operation_runtime.dispatch_ontology_operation_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type in {
        ManagedPipelineNodeType.GEOCODE.value,
        ManagedPipelineNodeType.WEB_ENRICH.value,
    }:
        _enrichment_runtime.dispatch_enrichment_node(
            session,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            now=now,
        )
        return
    if definition_node.node_type == ManagedPipelineNodeType.AGENT_RUN.value:
        _agent_task_runtime.dispatch_agent_task_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type == ManagedPipelineNodeType.STREAM_ANALYTICS.value:
        _stream_analytics_runtime.dispatch_stream_analytics_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type == ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value:
        dispatch = (
            _apply_mapping_runtime.dispatch_apply_mapping_node
            if _apply_mapping_runtime.is_apply_mapping_node(definition_node)
            else _datatable_materialization_runtime.dispatch_datatable_materialization_node
        )
        dispatch(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type in {
        ManagedPipelineNodeType.NOTIFICATION.value,
        ManagedPipelineNodeType.EXTERNAL_WEBHOOK.value,
        ManagedPipelineNodeType.CONNECTOR_WRITE.value,
    }:
        _writeback_runtime.dispatch_writeback_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type == ManagedPipelineNodeType.PROPERTY_WRITEBACK.value:
        _property_writeback_runtime.dispatch_property_writeback_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            ordered_nodes=ordered_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    if definition_node.node_type == ManagedPipelineNodeType.VIDEO_ANNOTATIONS.value:
        _video_markers_runtime.dispatch_video_markers_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            now=now,
        )
        return
    raise ManagedPipelineConflictError(
        f"node type {definition_node.node_type!r} is not executable in this slice"
    )
