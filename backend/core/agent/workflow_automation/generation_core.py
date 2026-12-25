"""Core in-session orchestration for pipeline_generate_workflow: resolves the
target definition, repairs/validates the payload, creates functions and
agent tasks, merges nodes/triggers into the definition, and kicks off a
verification run."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

from sqlmodel import col, select

from backend.core.agent.agent_project_assets import record_generated_workflow_asset
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.project_capabilities import project_capabilities_or_none
from backend.core.agent.workflow_automation.connector_hydration import (
    hydrate_connector_node_settings_from_existing_definition,
)
from backend.core.agent.workflow_automation.contract import (
    package_approval_blocker,
    workflow_blocker,
)
from backend.core.agent.workflow_automation.function_source_policy import (
    FunctionImportNotApprovedError,
)
from backend.core.agent.workflow_automation.generation_agent_tasks import (
    _create_agent_task_from_payload,
    _reuse_agent_task_from_payload,
)
from backend.core.agent.workflow_automation.generation_function_workbook_fill import (
    _apply_function_template,
)
from backend.core.agent.workflow_automation.generation_functions import (
    _create_function_from_payload,
    _ensure_package_requests,
)
from backend.core.agent.workflow_automation.generation_live_fit import (
    _validate_stream_workflow_fit,
)
from backend.core.agent.workflow_automation.generation_lookup import (
    _existing_workflow_by_name,
    _unique_workflow_name,
)
from backend.core.agent.workflow_automation.generation_payload import (
    _attach_conversation_assets_to_agent_node,
    _attach_conversation_assets_to_function_node,
    _payload_has_generation_nodes,
    _workflow_context_assets,
)
from backend.core.agent.workflow_automation.generation_response import (
    _generation_response,
    _setup_requirements,
)
from backend.core.agent.workflow_automation.generation_validation import (
    validate_boundary_node_payload,
    validate_generation_identity,
)
from backend.core.agent.workflow_automation.generation_verification_scope import (
    changed_node_keys,
    node_execution_fingerprints,
    verification_start_node_keys,
)
from backend.core.agent.workflow_automation.graph_builder import (
    workflow_nodes,
    workflow_triggers,
)
from backend.core.agent.workflow_automation.scope import WORKFLOW_AUTOMATION_KIND
from backend.core.auth.base import AuthUser
from backend.models.automation import (
    Function,
    FunctionPackageAccessRequest,
    WorkflowAgentTask,
)
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDefinitionUpdate,
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
)
from backend.models.projects.projects import Project


def _generate_workflow_in_session(
    session,
    *,
    project_id: uuid.UUID,
    conversation_id: uuid.UUID,
    auth_user: AuthUser,
    actor_id: uuid.UUID,
    payload: dict[str, Any],
    functions_payload: list[Any],
    agent_nodes_payload: list[Any],
    definition_id: uuid.UUID | None,
    name: str,
    invocation_context: AgentInvocationContext | None,
) -> dict[str, Any]:
    from backend.modules.managed_pipelines import (
        create_pipeline_definition,
        definition_to_parts,
        get_pipeline_definition,
        update_pipeline_definition,
    )

    if (
        project_capabilities_or_none(session, project_id, auth_user, "pipeline.automation.manage")
        is None
    ):
        return workflow_blocker("You do not have permission to generate a workflow in this project")
    project = session.get(Project, project_id)
    if project is None:
        return workflow_blocker("Project not found")
    if definition_id is None and name:
        existing_by_name = _existing_workflow_by_name(session, project=project, name=name)
        if existing_by_name is not None:
            definition_id = existing_by_name.id
    if definition_id is None and name:
        name = _unique_workflow_name(session, project=project, name=name)
    conversation_assets = _workflow_context_assets(
        session,
        project=project,
        conversation_id=conversation_id,
    )
    existing_nodes: list[Any] = []
    existing_triggers: list[Any] = []
    existing_node_keys: set[str] = set()
    if definition_id is not None:
        existing_for_hydration = get_pipeline_definition(
            session,
            project=project,
            definition_id=definition_id,
        )
        if existing_for_hydration.workspace_kind == WORKFLOW_AUTOMATION_KIND:
            hydrate_connector_node_settings_from_existing_definition(
                session,
                definition=existing_for_hydration,
                payload=payload,
            )
            # Incremental edits may hang new nodes off steps already on the
            # canvas, so their node_keys are valid dependency targets.
            existing_nodes, existing_triggers = definition_to_parts(session, existing_for_hydration)
            existing_node_keys = {node.node_key for node in existing_nodes}
    functions_payload = payload.get("functions") or []
    agent_nodes_payload = payload.get("agent_nodes") or []
    if not _payload_has_generation_nodes(payload, functions_payload, agent_nodes_payload):
        return workflow_blocker(
            "payload must include at least one connector_node, function, "
            "agent_node, analytics_node, ontology_node, or writeback_node"
        )
    try:
        _validate_stream_workflow_fit(
            session,
            project=project,
            payload=payload,
            existing_nodes=existing_nodes,
            existing_triggers=existing_triggers,
        )
    except ValueError as exc:
        return workflow_blocker(str(exc))
    validate_boundary_node_payload(session, project, payload)
    validate_generation_identity(payload, functions_payload, existing_node_keys=existing_node_keys)
    functions: dict[str, Function] = {}
    agent_tasks: dict[str, WorkflowAgentTask] = {}
    package_requests: list[FunctionPackageAccessRequest] = []
    for index, spec in enumerate(functions_payload):
        if not isinstance(spec, dict):
            return workflow_blocker(f"functions[{index}] must be an object")
        _attach_conversation_assets_to_function_node(spec, conversation_assets)
        _apply_function_template(
            session,
            project=project,
            spec=spec,
            index=index,
        )
        try:
            function = _create_function_from_payload(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                actor_id=actor_id,
                conversation_id=conversation_id,
                invocation_context=invocation_context,
                spec=spec,
                index=index,
            )
        except FunctionImportNotApprovedError as exc:
            # The function imports an undeclared but requestable package. Offer
            # the operator an approve action instead of a dead-end error; once
            # approved the agent re-authors with the package declared.
            if exc.requestable_packages:
                return package_approval_blocker(
                    str(exc),
                    blocked_imports=exc.blocked_imports,
                    requestable_packages=exc.requestable_packages,
                )
            return workflow_blocker(str(exc))
        functions[str(spec.get("key") or function.name)] = function
        package_requests.extend(
            _ensure_package_requests(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                actor_id=actor_id,
                requirements=function.package_requirements,
            )
        )
    # Node key -> the agent task the step is already bound to. Regenerating a
    # step reuses that task instead of minting a uniquified duplicate: a new
    # task is always draft, an unapproved task is an activation blocker, so
    # duplicating on every edit silently reverted the operator's approval and
    # knocked the automation back to draft (observed 6 times on one workflow,
    # each "fix this" round undoing the last approval).
    existing_task_id_by_node_key = {
        node.node_key: str((node.config or {}).get("agent_task_id") or "").strip()
        for node in existing_nodes
        if node.node_type == "agent_run"
    }
    for index, spec in enumerate(agent_nodes_payload):
        if not isinstance(spec, dict):
            return workflow_blocker(f"agent_nodes[{index}] must be an object")
        _attach_conversation_assets_to_agent_node(spec, conversation_assets)
        # The graph builder prefixes agent node keys ("qualify" -> "agent-qualify"),
        # so match the payload key in both forms against the existing canvas.
        spec_key = str(spec.get("node_key") or spec.get("key") or "").strip()
        bound_task_id = ""
        for candidate in (spec_key, f"agent-{spec_key}", f"agent_{spec_key}"):
            if candidate and candidate in existing_task_id_by_node_key:
                bound_task_id = existing_task_id_by_node_key[candidate]
                break
        task = None
        if bound_task_id:
            task = _reuse_agent_task_from_payload(
                session,
                project_id=project.id,
                task_id=bound_task_id,
                actor_id=actor_id,
                spec=spec,
                index=index,
            )
        if task is None:
            task = _create_agent_task_from_payload(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                actor_id=actor_id,
                spec=spec,
                index=index,
            )
        agent_tasks[str(spec.get("key") or spec.get("node_key") or task.name)] = task
    session.flush()

    nodes = workflow_nodes(
        payload,
        functions,
        functions_payload,
        agent_tasks,
        agent_nodes_payload,
        existing_node_keys=existing_node_keys,
    )
    triggers = workflow_triggers(payload)
    # Setup an operator still has to do before this automation works end to
    # end. It does not gate anything: the automation runs, and these are
    # reported so the operator knows what to finish.
    setup_requirements = _setup_requirements(package_requests)
    if any(trigger.trigger_type == "webhook" for trigger in triggers):
        setup_requirements.insert(
            0,
            "Provision the external trigger HMAC secret before the webhook can fire.",
        )
    # Snapshotted BEFORE the update: update_pipeline_definition replaces every
    # node row, so this is the only chance to capture what the graph looked
    # like. Empty means "verify everything", which is right for a newly
    # created workflow: nothing has ever produced output to reuse.
    nodes_before_update: dict[str, tuple[Any, ...]] = {}
    if definition_id is not None:
        existing = get_pipeline_definition(
            session,
            project=project,
            definition_id=definition_id,
        )
        if existing.workspace_kind != WORKFLOW_AUTOMATION_KIND:
            return workflow_blocker("Pipeline not found")
        # MERGE, never replace: updating an automation keeps every canvas
        # node the payload does not redefine (an agent asked to 'finish' a
        # workflow must not wipe the operator's existing steps), and keeps
        # the existing triggers when the payload sends none (an empty
        # trigger list would silently delete the operator's schedule).
        generated_keys = {node.node_key for node in nodes}
        existing_nodes_rows, existing_triggers_rows = definition_to_parts(session, existing)
        nodes_before_update = node_execution_fingerprints(existing_nodes_rows)
        carried_nodes = [
            ManagedPipelineNodeSpec(
                node_key=row.node_key,
                node_type=row.node_type,
                display_name=row.display_name,
                config=dict(row.config or {}),
                dependencies=[
                    ManagedPipelineDependencySpec(**dep) if isinstance(dep, dict) else dep
                    for dep in (row.dependencies or [])
                ],
                position=dict(row.position or {}),
                enabled=row.enabled,
            )
            for row in existing_nodes_rows
            if row.node_key not in generated_keys
        ]
        merged_nodes = [*carried_nodes, *nodes]
        update_values: dict[str, Any] = {
            "nodes": merged_nodes,
        }
        if triggers or not existing_triggers_rows:
            update_values["triggers"] = triggers
        if name:
            update_values["name"] = name
        if "description" in payload:
            update_values["description"] = payload.get("description")
        if "test_scenarios" in payload:
            update_values["test_scenarios"] = payload.get("test_scenarios")
        definition = update_pipeline_definition(
            session,
            project=project,
            definition_id=definition_id,
            body=ManagedPipelineDefinitionUpdate(**update_values),
            actor_id=actor_id,
        )
    else:
        definition = create_pipeline_definition(
            session,
            project=project,
            body=ManagedPipelineDefinitionCreate(
                project_id=project.id,
                name=name,
                description=payload.get("description"),
                workspace_kind="workflow_automation",
                nodes=nodes,
                triggers=triggers,
                test_scenarios=payload.get("test_scenarios") or [],
            ),
            actor_id=actor_id,
        )
    db_nodes, db_triggers = definition_to_parts(session, definition)
    # What the verification run below actually has to re-execute. An agent
    # repairing one step resends the whole graph, so "the payload named it" is
    # not the same as "it changed"; re-running the untouched steps is what
    # makes a one-line repair cost a full agent_run again. Both sides of this
    # comparison are stored rows, so normalization on save cannot hide an edit.
    changed_keys = changed_node_keys(nodes_before_update, db_nodes)
    # Snapshot nodes/triggers into plain values before the commit below expires
    # the ORM instances (expire_on_commit=True). _generation_response only reads
    # these fields, so reading them pre-commit avoids a post-commit re-SELECT that
    # raises ObjectDeletedError if a concurrent delete/cascade removed the row.
    node_snapshots = [
        SimpleNamespace(
            node_key=node.node_key,
            node_type=node.node_type,
            display_name=node.display_name,
            config=node.config or {},
            dependencies=node.dependencies or [],
            enabled=node.enabled,
        )
        for node in db_nodes
    ]
    trigger_snapshots = [
        SimpleNamespace(
            trigger_key=trigger.trigger_key,
            trigger_type=trigger.trigger_type,
            display_name=trigger.display_name,
            config=trigger.config or {},
            enabled=trigger.enabled,
        )
        for trigger in db_triggers
    ]
    if definition.tenant_id is not None:
        record_generated_workflow_asset(
            session,
            conversation_id=conversation_id,
            definition=definition,
            actor_id=actor_id,
        )
    verification_run = None
    verification_run_nodes: list[ManagedPipelineRunNode] = []
    # A generated automation is verified by running it. The only thing that can
    # stop that is a package request still awaiting review, because the run
    # would fail on an import it is not allowed to make.
    awaiting_packages = any(request.status == "requested" for request in package_requests)
    from backend.core.ontology.branch_scope import current_project_branch_id

    branch_id = current_project_branch_id()
    if not awaiting_packages:
        from backend.modules.managed_pipelines import start_pipeline_run

        input_fingerprints: dict[str, Any] = {"agent_verification_run": True}
        verification_start_keys = (
            verification_start_node_keys(
                session,
                definition=definition,
                changed_keys=changed_keys,
            )
            # A brand-new workflow has no prior graph to diff against, so every
            # node reads as changed. Run it whole.
            if nodes_before_update
            else []
        )
        verification_run = start_pipeline_run(
            session,
            project=project,
            definition_id=definition.id,
            project_branch_id=branch_id,
            trigger_reason="manual",
            actor_id=actor_id,
            input_fingerprints=input_fingerprints,
            start_node_keys=verification_start_keys,
            include_downstream=bool(verification_start_keys),
            advance_immediately=False,
        )
        verification_run_nodes = list(
            session.exec(
                select(ManagedPipelineRunNode)
                .where(ManagedPipelineRunNode.run_id == verification_run.id)
                .order_by(col(ManagedPipelineRunNode.node_key))
            ).all()
        )
    session.commit()
    if verification_run is not None:
        from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance

        enqueue_managed_pipeline_advance(
            run_id=verification_run.id,
            actor_id=actor_id,
            tenant_id=verification_run.tenant_id,
        )
    session.refresh(definition)
    return _generation_response(
        definition=definition,
        functions=functions,
        agent_tasks=agent_tasks,
        package_requests=package_requests,
        db_nodes=node_snapshots,
        db_triggers=trigger_snapshots,
        conversation_id=conversation_id,
        setup_requirements=setup_requirements,
        verification_run=verification_run,
        verification_run_nodes=verification_run_nodes,
        session=session,
    )
