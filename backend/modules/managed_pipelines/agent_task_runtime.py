"""Agent-task node runtime for managed pipelines."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session, col, select

import backend.core.ops.token_usage as token_usage
import backend.modules.managed_pipelines.events as _events
import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.core.agent.agent_project_assets import record_artifact_source_edges
from backend.core.agent.contracts import MutationRecorder
from backend.core.agent.goal_completion import resolve_pending_goal_completion
from backend.core.agent.goal_state import (
    account_goal_usage,
    load_agent_goal_state,
    record_goal_artifact,
)
from backend.core.agent.loop import AgentLoop
from backend.core.agent.prompts import build_system_prompt
from backend.core.auth.api_key_origin import api_key_origin_scope
from backend.core.auth.base import AuthUser
from backend.core.embeddings.factory import build_embedding_provider
from backend.core.llm.dispatch import (
    EmbeddingModelMissingError,
    get_active_agent,
    get_active_embedder,
)
from backend.core.ops.spend_gate import make_spend_gate
from backend.core.vectors.base import VectorStore
from backend.models.access.users import User
from backend.models.automation import (
    WorkflowAgentTask,
    WorkflowAgentTaskRunManifest,
)
from backend.models.communications.conversations import Conversation, Message
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.library.destinations import step_destination
from backend.modules.managed_pipelines.agent_task_common import (
    json_safe,
    postgres_json_safe_text,
)
from backend.modules.managed_pipelines.agent_task_conversation import (
    agent_actor,
    attach_pipeline_inputs_to_conversation,
    auth_user_for,
    create_conversation,
    rehydrate_static_inputs_from_snapshot,
)
from backend.modules.managed_pipelines.agent_task_goal_continuation import (
    continue_active_goal,
    run_follow_up_turn,
)
from backend.modules.managed_pipelines.agent_task_network_update_tool import (
    AgentTaskNetworkUpdateTool,
)
from backend.modules.managed_pipelines.agent_task_prompts import (
    agent_question,
    settings_from_config,
    summarize_inputs,
)
from backend.modules.managed_pipelines.agent_task_read_lineage import (
    AgentReadScope,
    recording_agent_reads,
)
from backend.modules.managed_pipelines.agent_task_runtime_contracts import (
    downstream_action_row_contracts,
)
from backend.modules.managed_pipelines.agent_task_runtime_docx import (
    _DOCX_RENDERER_UNAVAILABLE_MESSAGE,
    _document_renderer_available,
    _is_local_http_url,
    _requires_docx_render_verification,
)
from backend.modules.managed_pipelines.agent_task_runtime_gates import (
    COMPLETION_GATES,
    CompletionGateContext,
    _gate_full_table_coverage,
)
from backend.modules.managed_pipelines.agent_task_runtime_loop import _run_agent_loop, _run_async
from backend.modules.managed_pipelines.agent_task_runtime_tools import agent_task_tools
from backend.modules.managed_pipelines.agent_task_sink import (
    AgentTaskSink,
    PipelineNodeSink,
)
from backend.modules.managed_pipelines.definitions.snapshots import (
    definition_nodes_for_run,
    retry_policy_for_version,
)
from backend.modules.managed_pipelines.function_inputs import (
    function_inputs as _function_inputs,
)
from backend.modules.managed_pipelines.runs.records import run_nodes_for_run
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
    get_pipeline_run,
)
from backend.modules.managed_pipelines.trigger_bindings import (
    resolve_trigger_bindings,
    resolve_upstream_bindings,
    trigger_binding_paths,
)
from backend.modules.managed_pipelines.validation.refs import coerce_uuid
from backend.modules.search.agent_search import (
    cited_sources_from_claims,
    summarize_run_exploration,
)

# Scheduled agent tasks legitimately need far more loop turns than an
# interactive chat. A goal like "one appendix subsection per exported row"
# over thousands of rows means paginated stage_query exports plus dozens of
# incremental run_python assembly passes plus measurement passes between
# them, at roughly one tool call per loop iteration. The loop default
# default was sized for interactive conversations and cut a
# ~50-pass document assembly off mid-build. A far-off runaway backstop, not a
# work limit (compaction runs every turn): runaway runs remain bounded by the
# per-event inactivity timeout above, the run_python sandbox wall-clock/CPU
# caps, and operator cancellation via should_cancel.
AGENT_TASK_MAX_ITERATIONS = 2500

logger = logging.getLogger(__name__)


async def _worker_vector_store() -> VectorStore:
    """Acquire the budgeted store on the loop that will execute the agent."""

    from backend.workers.runtime import get_vector_store

    return get_vector_store()


def dispatch_agent_task_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    """Run a reusable Lodge agent task as a first-class pipeline node."""

    agent_task_id = coerce_uuid(definition_node.config.get("agent_task_id"), "agent_task_id")
    task = session.get(WorkflowAgentTask, agent_task_id)
    if task is None or task.project_id != project.id or task.tenant_id != project.tenant_id:
        raise ManagedPipelineValidationError("agent_task_id references a missing agent task")
    if task.archived_at is not None:
        raise ManagedPipelineConflictError("agent task is archived")
    if _requires_docx_render_verification(task.output_contract or {}):
        if not _document_renderer_available():
            raise ManagedPipelineValidationError(_DOCX_RENDERER_UNAVAILABLE_MESSAGE)

    definition_node = rehydrate_static_inputs_from_snapshot(session, definition_node, run_node)
    settings, inputs, downstream_row_contracts = _derive_execution_context(
        session,
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes=run_nodes,
    )
    user = agent_actor(session, project, actor_id)
    pipeline_run = session.get(ManagedPipelineRun, run_node.run_id)
    conversation = create_conversation(
        session,
        project=project,
        user=user,
        task=task,
        definition_id=run_node.definition_id,
        origin_api_key_ids=pipeline_run.origin_api_key_ids if pipeline_run is not None else (),
    )
    attach_pipeline_inputs_to_conversation(
        session,
        project=project,
        conversation=conversation,
        inputs=inputs,
        actor_id=user.id,
        run_node=run_node,
    )
    question = agent_question(
        task=task,
        settings=settings,
        inputs=inputs,
        run_node=run_node,
        project=project,
        downstream_row_contracts=downstream_row_contracts,
        output_role=str(definition_node.config.get("row_output_role") or "").strip() or None,
    )
    session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            role="user",
            content=question,
            metadata_json={
                "source": "managed_pipeline_agent_task",
                "managed_pipeline_run_node_id": str(run_node.id),
                "workflow_agent_task_id": str(task.id),
            },
        )
    )

    _run_state.mark_node_running(run_node, now)
    run_node.input_fingerprints = {
        "definition_node": _execution_graph.node_input_fingerprint(
            definition_node,
            {
                "agent_task_updated_at": task.updated_at.isoformat(),
                "input_assets": inputs,
            },
        )
    }
    run_node.counts = {
        "agent_task_id": str(task.id),
        "conversation_id": str(conversation.id),
        "input_count": len(inputs),
    }
    session.add(run_node)
    session.flush()
    run = get_pipeline_run(session, project=project, run_id=run_node.run_id)
    _events.emit_node_progress(
        session,
        run,
        run_node,
        phase="agent_running",
        phase_label="Working on this step",
        message=f"Working on {task.name}",
        counts=run_node.counts,
        now=now,
    )
    session.commit()

    # The agent loop itself runs OUTSIDE the advance pass, as its own queued
    # worker message. Running it inline made a "parallel" definition serial
    # (one advance = one agent at a time), coupled every node to one shared
    # session (a single killed connection cascaded PendingRollbackError
    # across every node), and held the advance transaction
    # open across multi-minute generations under the server's 60s
    # idle-in-transaction kill. The advance leaves the node ``running`` —
    # the same contract connector nodes use — and the executor re-advances
    # the run when it finishes.
    from backend.workers.agent_tasks import execute_agent_task_node

    execute_agent_task_node.send(
        str(run_node.id),
        str(run_node.run_id),
        str(actor_id) if actor_id is not None else None,
    )


def _derive_execution_context(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Derive (settings, inputs, downstream row contracts) for one node.

    Shared by dispatch (which seeds the question from them) and the queued
    executor (which rebuilds them for the loop); a divergence here would
    silently make the executed context differ from the seeded question.
    """

    settings = settings_from_config(definition_node.config)
    inputs = _function_inputs(session, project, definition_node, run_nodes)
    downstream_row_contracts = downstream_action_row_contracts(
        session,
        project=project,
        agent_node=definition_node,
        run_node=run_node,
    )
    return settings, inputs, downstream_row_contracts


def execute_dispatched_agent_task_node(
    session: Session,
    *,
    run_node_id: uuid.UUID,
) -> None:
    """Run one dispatched agent-task node; its outputs land in the step's folder.

    Agent steps are pipeline automation, so they never create items in the run
    owner's My files even though the agent acts with that person's authority.
    """
    located = session.exec(
        select(ManagedPipelineRun, ManagedPipelineRunNode.node_key)
        .join(ManagedPipelineRunNode, col(ManagedPipelineRunNode.run_id) == ManagedPipelineRun.id)
        .where(ManagedPipelineRunNode.id == run_node_id)
    ).first()
    if located is None:
        _execute_dispatched_agent_task_node(session, run_node_id=run_node_id)
        return
    run, node_key = located
    with step_destination(session, run.project_id, run.definition_id, node_key):
        _execute_dispatched_agent_task_node(session, run_node_id=run_node_id)


def _execute_dispatched_agent_task_node(
    session: Session,
    *,
    run_node_id: uuid.UUID,
) -> None:
    """Run one dispatched agent-task node to a successful terminal state.

    Executes on a worker in its own session. The dispatch half already
    validated the task, created the conversation, seeded the question
    message, and marked the node running; this half re-derives the execution
    context from durable state and runs the loop. Failure disposition
    (retry policy, blocked-status mapping) lives with the caller in
    ``record_agent_node_failure`` / ``reset_interrupted_agent_node``.
    """

    run_node = session.exec(
        select(ManagedPipelineRunNode)
        .where(ManagedPipelineRunNode.id == run_node_id)
        .with_for_update()
    ).first()
    if run_node is None:
        logger.warning("agent task run node %s no longer exists", run_node_id)
        return
    counts = dict(run_node.counts or {})
    if run_node.status != "running" or counts.get("execution_claimed_at"):
        logger.info(
            "agent task run node %s not claimable (status=%s claimed=%s)",
            run_node_id,
            run_node.status,
            counts.get("execution_claimed_at"),
        )
        session.rollback()
        return
    counts["execution_claimed_at"] = datetime.now(timezone.utc).isoformat()
    run_node.counts = counts
    session.add(run_node)
    session.commit()

    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("agent task run node has no run")
    project = session.get(Project, run.project_id)
    if project is None:
        raise ManagedPipelineValidationError("agent task run has no project")
    definition_node = definition_nodes_for_run(session, run).get(run_node.node_key)
    if definition_node is None:
        raise ManagedPipelineValidationError(
            f"definition no longer contains node {run_node.node_key}"
        )
    run_nodes = {node.node_key: node for node in run_nodes_for_run(session, run.id)}
    # Mirror the advance-time dispatch exactly: $trigger / $upstream bindings
    # resolve against this run BEFORE the config reaches the runtime, then
    # static inputs rehydrate from the run-node snapshot. Skipping these would
    # hand the loop the raw snapshot config while the seeded question was
    # built from the resolved one.
    if trigger_binding_paths(definition_node.config):
        definition_node = resolve_trigger_bindings(definition_node, run.input_fingerprints or {})
    definition_node = resolve_upstream_bindings(
        definition_node,
        run_nodes,
        session=session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    definition_node = rehydrate_static_inputs_from_snapshot(session, definition_node, run_node)

    agent_task_id = counts.get("agent_task_id")
    conversation_id = counts.get("conversation_id")
    if not agent_task_id or not conversation_id:
        raise ManagedPipelineValidationError(
            "dispatched agent task node is missing its task/conversation reference"
        )
    task = session.get(WorkflowAgentTask, uuid.UUID(str(agent_task_id)))
    conversation = session.get(Conversation, uuid.UUID(str(conversation_id)))
    if task is None or conversation is None:
        raise ManagedPipelineValidationError(
            "agent task or conversation for this node no longer exists"
        )
    # Re-assert dispatch-time ownership before running with it: ``counts`` is
    # a plain JSON column, and the queue hop opens a window in which the task
    # could be archived or re-scoped. The loop must never execute against a
    # task or conversation outside this run's project.
    if task.project_id != project.id or task.tenant_id != project.tenant_id:
        raise ManagedPipelineValidationError("agent_task_id references a task outside this project")
    if task.archived_at is not None:
        raise ManagedPipelineConflictError("agent task is archived")
    if conversation.project_id != project.id or conversation.tenant_id != project.tenant_id:
        raise ManagedPipelineValidationError(
            "agent task conversation is outside this run's project"
        )
    seeded = session.exec(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .where(Message.role == "user")
        .order_by(col(Message.created_at).asc())
    ).first()
    if seeded is None:
        raise ManagedPipelineValidationError("agent task conversation lost its seeded question")
    question = seeded.content or ""

    settings, inputs, downstream_row_contracts = _derive_execution_context(
        session,
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes=run_nodes,
    )
    # ``agent_actor`` re-applies the dispatch-time membership check (admin, or
    # same tenant as the project) instead of trusting whatever user id the
    # conversation row carries by the time the message is consumed.
    user = agent_actor(session, project, conversation.user_id)
    auth_user = auth_user_for(user, project)

    # Whatever the agent starts records the keys behind this run.
    with api_key_origin_scope(conversation.origin_api_key_ids):
        result = _run_agent_task(
            session,
            project=project,
            task=task,
            conversation=conversation,
            user=user,
            auth_user=auth_user,
            question=question,
            sink=PipelineNodeSink(run_node),
            governed_action_handoff=bool(downstream_row_contracts),
        )
    manifest_payload = {
        "agent_task": {
            "id": str(task.id),
            "name": task.name,
        },
        "conversation_id": str(conversation.id),
        "model_id": result.get("model_id"),
        "final_text": result["final_text"],
        "events": result["events"],
        "output_contract": task.output_contract or {},
        "stop_condition": task.stop_condition,
        "downstream_row_contracts": downstream_row_contracts,
        "inputs": summarize_inputs(inputs),
        "settings": settings,
    }
    manifest = WorkflowAgentTaskRunManifest(
        tenant_id=project.tenant_id,
        project_id=project.id,
        agent_task_id=task.id,
        conversation_id=conversation.id,
        run_node_id=run_node.id,
        manifest=manifest_payload,
    )
    session.add(manifest)
    session.flush()
    gate_context = CompletionGateContext(
        session=session,
        project=project,
        task=task,
        conversation=conversation,
        run_node=run_node,
        inputs=inputs,
        user_id=user.id,
        model_id=result.get("model_id"),
        result=result,
        downstream_row_contracts=downstream_row_contracts,
    )
    for gate in COMPLETION_GATES:
        gate(gate_context)
    generated_assets = gate_context.generated_assets
    output_assets = [
        {
            "asset_kind": AssetKind.CONVERSATION.value,
            "asset_id": str(conversation.id),
            "role": "agent_task_conversation",
            "display_name": task.name,
            "run_node_id": str(run_node.id),
            "agent_task_id": str(task.id),
            "workflow_agent_task_run_manifest_id": str(manifest.id),
            "materialized": True,
        },
        {
            "asset_kind": "workflow_agent_task_run",
            "asset_id": str(manifest.id),
            "role": "agent_task_run_manifest",
            "display_name": f"{task.name} run manifest",
            "run_node_id": str(run_node.id),
            "agent_task_id": str(task.id),
            "conversation_id": str(conversation.id),
            "materialized": False,
        },
        *generated_assets,
    ]
    now = datetime.now(timezone.utc)
    _run_state.mark_node_succeeded(
        run_node,
        now=now,
        counts={
            "phase": "complete",
            "agent_task_id": str(task.id),
            "conversation_id": str(conversation.id),
            "output_count": len(output_assets),
            "event_count": len(result["events"]),
        },
        output_assets=output_assets,
    )
    session.add(run_node)
    # The running→succeeded flip happens between advances, so the advance's
    # own snapshot diff never sees it; emit the transition event here with
    # the same shared mechanism the advance uses.
    _events.emit_node_diff_events(
        session,
        run,
        {run_node.node_key: "running"},
        {run_node.node_key: run_node},
        now=now,
    )
    session.commit()


def record_agent_node_failure(
    session: Session,
    *,
    run_node_id: uuid.UUID,
    exc: BaseException,
) -> None:
    """Apply the advance loop's failure disposition to a queued agent node.

    Mirrors ``advance_pipeline_run``'s except arms for inline nodes: a
    validation/conflict error maps through the blocked-status heuristic and
    never retries; anything else consumes one attempt against the
    definition's retry policy (reset to pending while budget remains, failed
    once it is spent).
    """

    from backend.modules.managed_pipelines.runs.execution_helpers import (
        _blocked_status_for_validation_error,
        _max_attempts,
    )

    run_node = session.exec(
        select(ManagedPipelineRunNode)
        .where(ManagedPipelineRunNode.id == run_node_id)
        .with_for_update()
    ).first()
    if run_node is None or run_node.status != "running":
        session.rollback()
        return
    before = {run_node.node_key: run_node.status}
    run = session.get(ManagedPipelineRun, run_node.run_id)
    max_attempts = 1
    definition_node: Optional[_execution_graph.ExecutionNode] = None
    if run is not None:
        definition = session.get(ManagedPipelineDefinition, run.definition_id)
        if definition is not None:
            max_attempts = _max_attempts(
                retry_policy_for_version(session, definition, run.definition_version)
            )
        definition_node = definition_nodes_for_run(session, run).get(run_node.node_key)
    now = datetime.now(timezone.utc)
    if isinstance(exc, (ManagedPipelineConflictError, ManagedPipelineValidationError)):
        blocked_status = (
            _blocked_status_for_validation_error(definition_node, exc)
            if definition_node is not None
            else None
        )
        _run_state.mark_node_failed(
            run_node,
            now=now,
            message=str(exc),
            status=blocked_status or "failed",
            exc=exc,
            kind=type(exc).__name__,
            where=f"node_key={run_node.node_key}",
            include_traceback=False,
        )
    elif run_node.attempt_count < max_attempts:
        _run_state.reset_node_for_retry(
            run_node,
            message=_run_state.unexpected_failure_message(exc),
            exc=exc if isinstance(exc, Exception) else None,
        )
    else:
        _run_state.mark_node_failed(
            run_node,
            now=now,
            message=_run_state.unexpected_failure_message(exc),
            exc=exc if isinstance(exc, Exception) else None,
            kind=type(exc).__name__,
            where=f"node_key={run_node.node_key}",
        )
    session.add(run_node)
    if run is not None:
        _events.emit_node_diff_events(session, run, before, {run_node.node_key: run_node}, now=now)
    session.commit()


def reset_interrupted_agent_node(
    session: Session,
    *,
    run_node_id: uuid.UUID,
    exc: BaseException,
) -> None:
    """Requeue a node whose worker was interrupted (deploy restart, time limit).

    An interruption is not the node's fault, so the reset hands the attempt
    back instead of consuming retry budget — mirroring how connector syncs
    treat a worker ``Shutdown`` as non-escalating. The next advance
    re-dispatches the node with a fresh conversation.
    """

    run_node = session.exec(
        select(ManagedPipelineRunNode)
        .where(ManagedPipelineRunNode.id == run_node_id)
        .with_for_update()
    ).first()
    if run_node is None or run_node.status != "running":
        session.rollback()
        return
    before = {run_node.node_key: run_node.status}
    run = session.get(ManagedPipelineRun, run_node.run_id)
    _run_state.reset_node_for_retry(
        run_node,
        message=(
            f"worker interrupted mid-execution ({type(exc).__name__}); "
            "node re-queued for a fresh attempt"
        ),
    )
    _run_state.refund_attempt(run_node)
    session.add(run_node)
    if run is not None:
        _events.emit_node_diff_events(
            session,
            run,
            before,
            {run_node.node_key: run_node},
            now=datetime.now(timezone.utc),
        )
    session.commit()


def active_agent_for_project(session: Session, project: Project) -> Any:
    """The agent model this project's tenant has configured.

    Resolved inside the project's tenant scope: a worker has no ambient tenant,
    so the lookup fell through to the deployment default and a tenant's own
    agent_model (and its spend settings) never applied to agent tasks.
    """
    from backend.core.middleware.tenant_context import tenant_scope

    with tenant_scope(project.tenant_id):
        return get_active_agent(session)


def _run_agent_task(
    session: Session,
    *,
    project: Project,
    task: WorkflowAgentTask,
    conversation: Conversation,
    user: User,
    auth_user: AuthUser,
    question: str,
    sink: AgentTaskSink,
    governed_action_handoff: bool,
    operation_run_id: uuid.UUID | None = None,
    report_follow_up: Callable[[dict[str, Any]], str | None] | None = None,
    mutation_recorder: MutationRecorder | None = None,
) -> dict[str, Any]:
    """Run one agent task to its final answer.

    ``report_follow_up`` lets the caller hand a finished agent one more turn
    when the deliverable it needs is missing (see ``run_follow_up_turn``).
    ``mutation_recorder`` is the caller's write-ahead record of the agent's
    gated calls (see ``AgentInvocationContext.mutation_recorder``).
    """

    def session_factory() -> Session:
        return Session(session.get_bind())

    # The configured model, not a pinned one. This resolved a ChatGPT Codex
    # model regardless of the agent_model setting, so an operator who switched
    # providers kept spending Codex quota on every pipeline agent task and hit
    # its rate limit with nothing saying the choice had been ignored.
    #
    # An agent task is ordinary agent work. The pin is for workloads judged
    # against a quality bar -- entity-resolution adjudication and the goal
    # judging measured against it -- which keep it.
    try:
        agent_config = active_agent_for_project(session, project)
    except RuntimeError as exc:
        raise ManagedPipelineConflictError(str(exc)) from exc
    embedder = None
    vectors = None
    try:
        embed_cfg = get_active_embedder(session)
        embedder = build_embedding_provider(embed_cfg)
        vectors = _run_async(_worker_vector_store())
    except RuntimeError as exc:
        if not isinstance(exc, EmbeddingModelMissingError):
            raise

    from backend.core.agent.context import build_agent_context

    tools, data_sources = build_agent_context(
        project.id,
        user.id,
        embedder,
        vectors,
        session_factory,
        conversation_id=conversation.id,
        # Scheduled runs expose no operator-facing workspace controls.
        active_workspaces=[],
        active_workspace_id=str(conversation.seeded_workspace_id)
        if conversation.seeded_workspace_id is not None
        else None,
        active_workspace_kind="workflow_automation",
        auth_user=auth_user,
    )
    tools = agent_task_tools(
        tools,
        session_factory=session_factory,
        project_id=project.id,
        user_id=user.id,
        auth_user=auth_user,
        governed_action_handoff=governed_action_handoff,
        operation_run_id=operation_run_id,
    )
    if (task.output_contract or {}).get("requires_network_update") is True:
        tools.append(
            AgentTaskNetworkUpdateTool(
                session_factory,
                project_id=project.id,
                user_id=user.id,
                run_node_id=sink.correlation_id,
            )
        )
    images_to_model = bool(
        getattr(
            agent_config,
            "images_to_model",
            getattr(agent_config, "supports_vision", False),
        )
    )
    from backend.core.agent.tool_discovery import initially_visible_tools

    agent = AgentLoop(
        api_key=agent_config.api_key,
        model=agent_config.model,
        tools=tools,
        # Scheduled agent tasks carry a raised iteration cap because their
        # turn count scales with the deliverable, which makes them the most
        # likely run to cross a budget mid-flight. Scope is captured from
        # the job's own project/user rather than an ambient contextvar,
        # since this runs on a worker with no request in scope.
        spend_gate=make_spend_gate(
            session_factory,
            tenant_id=project.tenant_id,
            user_id=user.id,
        ),
        system_prompt=build_system_prompt(
            project.name,
            initially_visible_tools(tools),
            data_sources,
            workspace_context={
                "kind": "workflow_automation",
                "workflow_id": str(conversation.seeded_workspace_id)
                if conversation.seeded_workspace_id is not None
                else None,
                "agent_task": task.name,
            },
            tab_summaries=[],
            # Same visual-inspection guidance the chat path uses, gated on
            # whether rendered images actually reach this model.
            supports_vision_images=images_to_model,
        ),
        base_url=agent_config.base_url,
        provider=agent_config.provider,
        client_type=agent_config.client_type,
        supports_reasoning=agent_config.supports_reasoning,
        # Scheduled tasks build app workspaces with the same tools as the chat
        # path, so they need the same room to write a formatted source file.
        max_tokens=agent_config.output_token_ceiling,
        context_window=agent_config.context_window,
        conversation_id=conversation.id,
        user_id=user.id,
        # Scheduled work runs unattended. Having a conversation is not the
        # same as having an operator: this one exists so the run has a
        # transcript, but nobody is streaming it, so an approval prompt
        # would sit unanswered until it timed out and the task would fail
        # having written nothing. The scheduling itself is the
        # authorisation; the transcript records what was applied.
        permission_mode="auto",
        max_iterations=AGENT_TASK_MAX_ITERATIONS,
        supports_vision=images_to_model,
        agent_goal_state=load_agent_goal_state(session_factory, conversation.id),
        goal_usage_recorder=lambda tokens, elapsed: account_goal_usage(
            session_factory,
            conversation_id=conversation.id,
            tokens=tokens,
            elapsed_seconds=elapsed,
        ),
        goal_completion_recorder=lambda goal_id, accept, final_text: (
            resolve_pending_goal_completion(
                session_factory,
                goal_id=uuid.UUID(goal_id),
                accept=accept,
                final_text=final_text,
            )
        ),
        goal_artifact_recorder=lambda artifact: record_goal_artifact(
            session_factory,
            conversation_id=conversation.id,
            artifact=artifact,
        ),
        mutation_recorder=mutation_recorder,
    )
    read_scope = AgentReadScope(
        project_id=project.id,
        tenant_id=project.tenant_id,
        conversation_id=conversation.id,
        user_id=user.id,
        model_id=agent_config.model,
        operation_run_id=operation_run_id,
    )
    with recording_agent_reads(session_factory, read_scope) as read_lineage:
        result = _run_agent_loop(
            agent,
            [{"role": "user", "content": question}],
            run_id=sink.run_id,
            node_key=sink.node_key,
        )
        result, _ = continue_active_goal(
            session, session_factory, agent, result, project, conversation, sink
        )
        if report_follow_up is not None:
            result = run_follow_up_turn(
                session,
                agent,
                result,
                project,
                conversation,
                sink,
                prompt_for=report_follow_up,
            )
    result["read_lineage"] = read_lineage.as_dict()
    session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conversation.id,
            role="assistant",
            content=postgres_json_safe_text(str(result["final_text"])),
            metadata_json={"research_events": json_safe(result["events"])},
        )
    )
    if agent.delivered_artifacts:
        # Link every source the run consulted to the delivered artifact(s):
        # the artifact's own provenance, complementing the node-level
        # input->output edges recorded by record_agent_task_input_output_edges.
        record_artifact_source_edges(
            session,
            project_id=project.id,
            conversation_id=conversation.id,
            user_id=user.id,
            model_id=agent_config.model,
            artifacts=agent.delivered_artifacts,
            source_refs=agent.consulted_source_refs,
            claim_citations=agent.final_claim_citations,
            refs_truncated=agent.consulted_refs_truncated,
        )
    coverage = summarize_run_exploration(
        session,
        conversation_id=conversation.id,
        consulted_refs=agent.consulted_source_refs,
        cited_refs=cited_sources_from_claims(agent.final_claim_citations),
    )
    if coverage:
        sink.record_counts(session, search_coverage=coverage)
    if agent.unfunded_input_tokens or agent.unfunded_output_tokens:
        token_usage.record_usage(
            session=session,
            user_id=user.id,
            provider=agent_config.provider,
            model_id=agent_config.model,
            input_tokens=agent.unfunded_input_tokens,
            output_tokens=agent.unfunded_output_tokens,
            cached_input_tokens=agent.unfunded_cached_input_tokens,
            conversation_id=conversation.id,
        )
    return {**result, "model_id": agent_config.model}


__all__ = [
    "AGENT_TASK_MAX_ITERATIONS",
    "CompletionGateContext",
    "_gate_full_table_coverage",
    "_is_local_http_url",
    "_run_async",
    "agent_task_tools",
    "dispatch_agent_task_node",
    "downstream_action_row_contracts",
]
