"""Connector-node runtime contract for managed-pipeline execution."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import or_
from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.runs.state as _run_state
import backend.modules.managed_pipelines.runtime.connector_assets as _connector_assets
import backend.modules.managed_pipelines.runtime.connector_inputs as _connector_inputs
from backend.core.connectors.jobs.dispatch import (
    acquire_dispatch_lock,
    dispatch_connector_sync,
    recover_stale_dispatch_lock,
    release_dispatch_lock,
)
from backend.core.connectors.sources import SourceRegistry
from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import is_owned_by
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.enums import ManagedPipelineTriggerType
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.dispatch.connector_events import run_event_ids
from backend.modules.managed_pipelines.dispatch.contracts import (
    FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID,
)
from backend.modules.managed_pipelines.graph.execution import ExecutionNode, node_input_fingerprint
from backend.modules.managed_pipelines.runtime.connector_apply import (
    apply_job_to_run_node,
    mark_completed_connector_nodes,
)
from backend.modules.managed_pipelines.runtime.connector_helpers import (
    CONNECTOR_DISPATCH_MODE_OBSERVE,
    CONNECTOR_DISPATCH_MODE_PIPELINE,
    CONNECTOR_SUPPRESS_OUTPUTS_KEY,
    LIVE_STREAM_PREVIEW_CAPTURE_SECONDS,
    LIVE_STREAM_PREVIEW_CONNECTOR_TYPES,
    _assert_connector_runnable,
    _coerce_uuid,
)
from backend.modules.managed_pipelines.runtime.connector_job_lookup import (
    _active_dispatch_lock_job,
    _completed_upstream_connector_job,
    _latest_completed_connector_job,
    _stream_trigger_connector_id,
)
from backend.modules.managed_pipelines.runtime.connector_lifecycle import (
    cancel_pending_and_running,
    reconcile_connector_node,
)
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)

__all__ = [
    "CONNECTOR_DISPATCH_MODE_OBSERVE",
    "CONNECTOR_DISPATCH_MODE_PIPELINE",
    "CONNECTOR_SUPPRESS_OUTPUTS_KEY",
    "LIVE_STREAM_PREVIEW_CAPTURE_SECONDS",
    "LIVE_STREAM_PREVIEW_CONNECTOR_TYPES",
    "apply_job_to_run_node",
    "cancel_pending_and_running",
    "connector_dispatch_mode",
    "dispatch_connector_node",
    "mark_completed_connector_nodes",
    "reconcile_connector_node",
]


def connector_dispatch_mode(
    pipeline_run: ManagedPipelineRun | None,
    config: dict[str, Any],
    connector_id: uuid.UUID,
) -> str:
    """Whether a connector node pulls the connector itself or observes a sync.

    An explicit ``dispatch_mode`` wins. Otherwise default to ``pipeline`` (pull
    inline) so a connector that feeds downstream actually produces data on a
    manual or scheduled run. ``observe`` only makes sense when the sync already
    happened out-of-band, which for a managed pipeline is a
    connector-completion-triggered run: there, the connector whose completion
    fired the run is observed (re-pulling would duplicate the trigger's own
    sync), while any other connector in the same graph still pulls inline.

    Lineage reads the same rule: the pipeline runs a connector only in
    ``pipeline`` mode.
    """
    configured_mode = config.get("dispatch_mode")
    if configured_mode:
        return str(configured_mode)
    if (
        pipeline_run is None
        or pipeline_run.trigger_reason != ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value
    ):
        return CONNECTOR_DISPATCH_MODE_PIPELINE
    completed = (pipeline_run.input_fingerprints or {}).get(FINGERPRINT_KEY_COMPLETED_CONNECTOR_ID)
    if completed is None:
        return CONNECTOR_DISPATCH_MODE_OBSERVE
    try:
        completed_id = uuid.UUID(str(completed))
    except (TypeError, ValueError):
        return CONNECTOR_DISPATCH_MODE_OBSERVE
    return (
        CONNECTOR_DISPATCH_MODE_OBSERVE
        if completed_id == connector_id
        else CONNECTOR_DISPATCH_MODE_PIPELINE
    )


def dispatch_connector_node(
    session: Session,
    *,
    project: Project,
    definition_node: ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    """Dispatch or observe a connector sync for this pipeline node."""
    connector_id = _coerce_uuid(definition_node.config.get("connector_id"), "connector_id")
    connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    if (
        connector is None
        or connector.project_id != project.id
        or connector.tenant_id != project.tenant_id
    ):
        raise ManagedPipelineValidationError("connector_id references a missing connector")

    dispatch_mode = connector_dispatch_mode(
        session.get(ManagedPipelineRun, run_node.run_id),
        definition_node.config,
        connector_id,
    )
    if dispatch_mode == CONNECTOR_DISPATCH_MODE_PIPELINE:
        _dispatch_pipeline_connector_node(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes=run_nodes,
            actor_id=actor_id,
            connector=connector,
            now=now,
        )
        return

    if dispatch_mode != CONNECTOR_DISPATCH_MODE_OBSERVE:
        raise ManagedPipelineValidationError("dispatch_mode must be either 'observe' or 'pipeline'")

    latest_job_stmt = (
        select(IngestionJob)
        .where(IngestionJob.connector_id == connector_id)
        .where(IngestionJob.project_id == project.id)
    )
    if project.tenant_id is None:
        latest_job_stmt = latest_job_stmt.where(col(IngestionJob.tenant_id).is_(None))
    else:
        latest_job_stmt = latest_job_stmt.where(
            or_(
                col(IngestionJob.tenant_id).is_(None),
                col(IngestionJob.tenant_id) == project.tenant_id,
            )
        )
    latest_job = session.exec(
        latest_job_stmt.order_by(col(IngestionJob.created_at).desc()).limit(1)
    ).first()

    if latest_job is None:
        _run_state.mark_node_skipped(
            run_node,
            now=now,
            reason=("no upstream connector sync to observe; the connector has not run yet"),
        )
        session.add(run_node)
        return

    run_node.input_fingerprints = {
        "definition_node": node_input_fingerprint(
            definition_node,
            {
                "observed_job_id": str(latest_job.id),
                CONNECTOR_SUPPRESS_OUTPUTS_KEY: bool(
                    definition_node.config.get(CONNECTOR_SUPPRESS_OUTPUTS_KEY)
                ),
            },
        )
    }
    run_node.output_assets = [_connector_assets.ingestion_job_asset(latest_job.id, connector.id)]
    apply_job_to_run_node(
        run_node,
        latest_job,
        now=now,
        session=session,
        suppress_connector_outputs=bool(definition_node.config.get(CONNECTOR_SUPPRESS_OUTPUTS_KEY)),
    )
    session.add(run_node)
    session.flush()


def _persist_connector_node_config(
    session: Session,
    *,
    connector: ConnectorConfig,
    config_overrides: dict[str, Any],
) -> None:
    """Durably store a connector_sync node's source settings on the connector.

    Merge declared source settings so they survive pipeline regeneration.
    Branch runs do not mutate an inherited Main connection.
    """
    # An inherited connection is read-only; its per-run overrides still dispatch.
    branch_id = current_project_branch_id()
    if not config_overrides or (
        branch_id is not None and not is_owned_by(connector, branch_id, session)
    ):
        return
    try:
        spec = SourceRegistry.get(connector.connector_type).spec()
    except Exception:  # noqa: BLE001 - unknown/spec-less sources just skip persistence.
        return
    allowed_keys = set((spec.config_schema or {}).get("properties") or {})
    if not allowed_keys:
        return
    persisted = {key: value for key, value in config_overrides.items() if key in allowed_keys}
    if not persisted:
        return
    current = dict(connector.config_json or {})
    merged = {**current, **persisted}
    if merged == current:
        return
    connector.config_json = merged
    session.add(connector)
    session.flush()


def _dispatch_pipeline_connector_node(
    session: Session,
    *,
    project: Project,
    definition_node: ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    connector: ConnectorConfig,
    now: datetime,
) -> None:
    _assert_connector_runnable(connector)
    upstream_job = _completed_upstream_connector_job(
        session,
        project=project,
        definition_node=definition_node,
        run_nodes=run_nodes,
        connector_id=connector.id,
    )
    if upstream_job is not None:
        suppress_connector_outputs = bool(
            definition_node.config.get(CONNECTOR_SUPPRESS_OUTPUTS_KEY)
        )
        run_node.input_fingerprints = {
            "definition_node": node_input_fingerprint(
                definition_node,
                {
                    "reused_upstream_job_id": str(upstream_job.id),
                    CONNECTOR_SUPPRESS_OUTPUTS_KEY: suppress_connector_outputs,
                },
            )
        }
        apply_job_to_run_node(
            run_node,
            upstream_job,
            now=now,
            session=session,
            suppress_connector_outputs=suppress_connector_outputs,
        )
        session.add(run_node)
        session.flush()
        return
    pipeline_run = session.get(ManagedPipelineRun, run_node.run_id)
    step_overrides = _connector_inputs.connector_runtime_config_overrides(
        definition_node, run_nodes
    )
    # Only the step's own settings are saved on the connection. A replay's
    # settings (from the job being replayed) apply to this run's dispatch alone.
    _persist_connector_node_config(session, connector=connector, config_overrides=step_overrides)
    config_overrides = {
        **step_overrides,
        **_replayed_connector_config(pipeline_run, definition_node.node_key),
    }
    trigger_reason = pipeline_run.trigger_reason if pipeline_run is not None else None
    is_stream_trigger = trigger_reason == ManagedPipelineTriggerType.STREAM.value
    stream_trigger_connector_id = _stream_trigger_connector_id(pipeline_run)
    if (
        is_stream_trigger
        and stream_trigger_connector_id is not None
        and stream_trigger_connector_id != connector.id
    ):
        latest_job = _latest_completed_connector_job(
            session,
            project=project,
            connector_id=connector.id,
            config_overrides=config_overrides,
        )
        if latest_job is not None:
            suppress_connector_outputs = bool(
                definition_node.config.get(CONNECTOR_SUPPRESS_OUTPUTS_KEY)
            )
            run_node.input_fingerprints = {
                "definition_node": node_input_fingerprint(
                    definition_node,
                    {
                        "reused_latest_stream_sibling_job_id": str(latest_job.id),
                        "config_overrides": config_overrides,
                        CONNECTOR_SUPPRESS_OUTPUTS_KEY: suppress_connector_outputs,
                    },
                )
            }
            apply_job_to_run_node(
                run_node,
                latest_job,
                now=now,
                session=session,
                suppress_connector_outputs=suppress_connector_outputs,
            )
            session.add(run_node)
            session.flush()
            return
    recover_stale_dispatch_lock(session, connector.id)
    if not acquire_dispatch_lock(connector.id):
        active_job = _active_dispatch_lock_job(
            session,
            project=project,
            connector_id=connector.id,
            config_overrides=config_overrides,
        )
        if active_job is None:
            _coalesce_connector_conflict(
                session,
                project=project,
                definition_node=definition_node,
                run_node=run_node,
                connector=connector,
                config_overrides=config_overrides,
                now=now,
            )
            return
        run_node.input_fingerprints = {
            "definition_node": node_input_fingerprint(
                definition_node,
                {
                    "reused_active_job_id": str(active_job.id),
                    "config_overrides": config_overrides,
                    CONNECTOR_SUPPRESS_OUTPUTS_KEY: bool(
                        definition_node.config.get(CONNECTOR_SUPPRESS_OUTPUTS_KEY)
                    ),
                },
            )
        }
        run_node.output_assets = [
            _connector_assets.ingestion_job_asset(active_job.id, connector.id)
        ]
        _run_state.mark_node_running(run_node, now=now)
        run_node.counts = _connector_assets.carry_live_counts(
            run_node.counts, _connector_assets.job_counts(active_job)
        )
        session.add(run_node)
        session.flush()
        return
    try:
        # A run started by the connection's webhook events reads exactly the
        # batch it claimed when it was created.
        webhook_event_ids = run_event_ids(session, connector, run_node.run_id)
        dispatch_context: dict[str, Any] = {
            "source": "managed_pipeline",
            "pipeline_run_id": str(run_node.run_id),
            "pipeline_node_key": definition_node.node_key,
            "trigger_reason": trigger_reason,
            "stream_trigger": is_stream_trigger,
            CONNECTOR_SUPPRESS_OUTPUTS_KEY: bool(
                definition_node.config.get(CONNECTOR_SUPPRESS_OUTPUTS_KEY)
            ),
        }
        if webhook_event_ids:
            dispatch_context["webhook_event_ids"] = webhook_event_ids
        job_id = dispatch_connector_sync(
            session,
            connector,
            started_by=actor_id or project.owner_id,
            background=actor_id is None
            or trigger_reason != ManagedPipelineTriggerType.MANUAL.value,
            config_overrides=config_overrides,
            dispatch_context=dispatch_context,
        )
    except ManagedPipelineConflictError:
        release_dispatch_lock(connector.id)
        _coalesce_connector_conflict(
            session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            connector=connector,
            config_overrides=config_overrides,
            now=now,
        )
        return
    except Exception:
        release_dispatch_lock(connector.id)
        raise

    run_node.input_fingerprints = {
        "definition_node": node_input_fingerprint(
            definition_node,
            {
                "dispatched_job_id": str(job_id),
                "config_overrides": config_overrides,
                CONNECTOR_SUPPRESS_OUTPUTS_KEY: bool(
                    definition_node.config.get(CONNECTOR_SUPPRESS_OUTPUTS_KEY)
                ),
            },
        )
    }
    run_node.output_assets = [_connector_assets.ingestion_job_asset(job_id, connector.id)]
    _run_state.mark_node_running(run_node, now=now)
    session.add(run_node)
    session.flush()


def _replayed_connector_config(
    pipeline_run: ManagedPipelineRun | None, node_key: str
) -> dict[str, Any]:
    """Settings a replay run reuses from the sync that produced the replayed tables."""
    from backend.modules.managed_pipelines.connector_pipelines.reruns import (
        REPLAY_CONNECTOR_CONFIG_KEY,
    )

    by_step = (
        (pipeline_run.input_fingerprints or {}).get(REPLAY_CONNECTOR_CONFIG_KEY)
        if (pipeline_run is not None)
        else None
    )
    config = by_step.get(node_key) if isinstance(by_step, dict) else None
    return dict(config) if isinstance(config, dict) else {}


def _coalesce_connector_conflict(
    session: Session,
    *,
    project: Project,
    definition_node: ExecutionNode,
    run_node: ManagedPipelineRunNode,
    connector: ConnectorConfig,
    config_overrides: dict[str, Any],
    now: datetime,
) -> None:
    latest_job = _latest_completed_connector_job(
        session,
        project=project,
        connector_id=connector.id,
        config_overrides=config_overrides,
    )
    if latest_job is not None:
        suppress_connector_outputs = bool(
            definition_node.config.get(CONNECTOR_SUPPRESS_OUTPUTS_KEY)
        )
        run_node.input_fingerprints = {
            "definition_node": node_input_fingerprint(
                definition_node,
                {
                    "reused_latest_stream_conflict_job_id": str(latest_job.id),
                    "config_overrides": config_overrides,
                    CONNECTOR_SUPPRESS_OUTPUTS_KEY: suppress_connector_outputs,
                },
            )
        }
        apply_job_to_run_node(
            run_node,
            latest_job,
            now=now,
            session=session,
            suppress_connector_outputs=suppress_connector_outputs,
        )
        session.add(run_node)
        session.flush()
        return
    _run_state.mark_node_skipped(
        run_node,
        now=now,
        reason="connector sync already in progress; coalesced with active sync",
    )
    run_node.counts = {"connector_sync_coalesced": 1}
    session.add(run_node)
    session.flush()
