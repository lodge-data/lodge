"""Bridge from an operation run into the shared agent-task runtime.

Everything here is assembling what the runtime already expects -- a project, a
task, a conversation, an actor, a question, and a sink. The runtime itself is
untouched, which is the whole reason the sink seam was extracted first: an
agent executes through one path regardless of whether a pipeline node or an
operation asked for it.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.auth.api_key_origin import api_key_origin_scope
from backend.models.automation import AgentProjectAsset, WorkflowAgentTask
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_evidence import entity_media_files
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.record_rendering import render_entity

#: Bounds the object description handed to the agent. A prospect with a large
#: property blob should not push the actual instruction out of the prompt.
#: Bounds the evidence files staged for one run; the agent's image budget per
#: render is smaller still.
_MAX_EVIDENCE_FILES = 20


def invoke_agent_task_for_operation(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    sink: Any,
) -> dict[str, Any]:
    """Run with the persisted authorizer's current access, including on a worker."""
    from backend.modules.ontology.operations.authority import run_effect_scope

    with run_effect_scope(session, run):
        return _invoke_agent_task_for_operation(
            session, run=run, operation_type=operation_type, sink=sink
        )


def _invoke_agent_task_for_operation(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    sink: Any,
) -> dict[str, Any]:
    from backend.models.knowledge.entities import Entity
    from backend.modules.managed_pipelines.agent_task_conversation import (
        agent_actor,
        auth_user_for,
        create_conversation,
    )
    from backend.modules.managed_pipelines.agent_task_runtime import _run_agent_task
    from backend.modules.ontology.operations.agent_interruption import agent_change_recorder

    agent_task_id = (operation_type.adapter_config or {}).get("agent_task_id")
    task = session.get(WorkflowAgentTask, agent_task_id, populate_existing=True)
    if task is None or task.project_id != run.project_id:
        raise OperationValidationError("agent task referenced by this operation is unavailable")
    if task.archived_at is not None:
        raise OperationValidationError("agent task is archived")

    project = session.get(Project, run.project_id)
    if project is None:
        raise OperationValidationError("operation run project is unavailable")
    target = session.get(Entity, run.target_entity_id, populate_existing=True)
    if target is None or target.project_id != run.project_id:
        raise OperationValidationError("operation run target is unavailable")

    from backend.core.auth.asset_capability import verify_project_capability
    from backend.modules.ontology.operations.authority import writing_actor_id

    user = agent_actor(session, project, writing_actor_id(run))
    auth_user = auth_user_for(user, project)
    verify_project_capability(session, project.id, auth_user, "agent.use")
    conversation = create_conversation(
        session,
        project=project,
        user=user,
        task=task,
        # The operation type is the durable thing this conversation belongs
        # to; there is no pipeline definition to anchor on.
        definition_id=operation_type.id,
        origin_api_key_ids=run.origin_api_key_ids,
    )
    evidence_files = _attach_target_evidence_files(
        session,
        project=project,
        conversation_id=conversation.id,
        target=target,
        actor_id=user.id,
    )
    # The agent's tools write in their own sessions (report_operation_result
    # commits separately so a report survives a later rollback). An uncommitted
    # conversation is invisible to them, so its provenance edge failed as a
    # missing endpoint and every report was lost after the agent had finished.
    # The pipeline path commits before its loop for the same reason.
    session.commit()
    rendered_target = render_entity(session, target, operation="agent")
    if rendered_target is None:
        raise OperationValidationError("operation target is unavailable to the agent")
    with api_key_origin_scope(conversation.origin_api_key_ids):
        return _run_agent_task(
            session,
            project=project,
            task=task,
            conversation=conversation,
            user=user,
            auth_user=auth_user,
            question=_question(
                operation_type,
                run,
                target,
                goal=task.goal_prompt,
                files=evidence_files,
                properties=rendered_target["properties"],
            ),
            sink=sink,
            # An operation's own effect_schema is what writes. Passing the run id
            # makes that true rather than merely intended: it gives the agent
            # ``report_operation_result`` and withholds the governed-operation
            # tools, so the values it establishes flow through the operation's
            # declared parameters and effects instead of around them.
            #
            # This argument stays False because the handoff it names is the
            # pipeline one; the operation binding above is what governs the
            # tool manifest here.
            governed_action_handoff=False,
            operation_run_id=run.id,
            report_follow_up=lambda result: missing_report_prompt(
                session, run_id=run.id, operation_type=operation_type, result=result
            ),
            # Every change the agent is allowed to make is recorded before it
            # runs, so a deploy that kills this attempt can tell whether a
            # fresh agent could repeat it (see agent_interruption).
            mutation_recorder=agent_change_recorder(
                lambda: Session(session.get_bind()), operation_run_id=run.id
            ),
        )


def missing_report_prompt(
    session: Session,
    *,
    run_id: uuid.UUID,
    operation_type: OntologyOperationTypeDefinition,
    result: dict[str, Any],
) -> str | None:
    """What to tell an agent that finished without an accepted report, or None.

    On document extraction runs, agents ended their turn with verified facts in
    hand and no accepted report: some after rejected calls ("the tool rejected
    my quotes, so nothing was submitted"), some without calling at all because
    they judged a partial extraction not worth reporting. Each run then failed
    and wrote nothing. The runner already said how a run ends; this says it
    again at the one moment it matters, with the run's actual state.

    Read from a fresh session: the report tool commits in its own session, so
    the caller's copy of the run does not show a report made during the turn.
    """
    from backend.modules.ontology.operations.agent_result import REPORTED_PARAMETERS_KEY
    from backend.modules.ontology.operations.effects import declared_effects

    if not declared_effects(operation_type):
        # Nothing is applied from a report, so a run without one still succeeds.
        return None
    with Session(session.get_bind()) as fresh:
        current = fresh.get(OntologyOperationRun, run_id)
        if current is None or current.status != "executing":
            return None
        if (current.result or {}).get(REPORTED_PARAMETERS_KEY):
            return None
    rejected = any(
        isinstance(event, dict)
        and event.get("type") == "tool_result"
        and event.get("tool") == "report_operation_result"
        and event.get("is_error")
        for event in result.get("events") or []
    )
    return _REPORT_AFTER_REJECTION if rejected else _REPORT_NEVER_MADE


def _attach_target_evidence_files(
    session: Session,
    *,
    project: Project,
    conversation_id: uuid.UUID,
    target: Any,
    actor_id: uuid.UUID,
) -> list[str]:
    """Give the agent the files cited as its target's media evidence.

    A receipt photo or signed PDF attached to an object is usually the thing
    the operation is about, but the agent only receives the object's
    properties as text. Attaching the files to the run's conversation stages
    them under ``inputs/`` for ``run_python``, where the agent can open them.
    Returns their filenames.
    """
    files = entity_media_files(session, target, limit=_MAX_EVIDENCE_FILES)
    for file_asset in files:
        session.add(
            AgentProjectAsset(
                tenant_id=project.tenant_id,
                project_id=project.id,
                conversation_id=conversation_id,
                asset_kind=AssetKind.FILE.value,
                asset_id=file_asset.id,
                display_name=(file_asset.name or file_asset.filename)[:256],
                summary="Evidence attached to the operation's target object",
                metadata_json={"source": "operation_target_evidence"},
                created_by=actor_id,
            )
        )
    return [f.filename for f in files]


def _question(
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Any,
    *,
    goal: str | None = None,
    files: list[str] | None = None,
    properties: dict[str, Any] | None = None,
) -> str:
    """What the agent is being asked, about which object.

    The agent task's goal is the instruction; the rest names the subject, which
    is the one thing a per-object invocation knows that a batch one does not.
    Without the goal the agent saw only an operation name and a property dump,
    and reported nothing because it had not been told what to establish.
    """
    import json

    properties_text = json.dumps(properties or {}, default=str, sort_keys=True)
    parameters = json.dumps(dict(run.parameters or {}), default=str, sort_keys=True)
    subject = (
        f"Operation: {operation_type.display_name or operation_type.name}\n"
        f"Target {target.entity_type}: {target.canonical_name} (id {target.id})\n"
        f"Target properties: {properties_text}\n"
        f"Operation parameters: {parameters}"
    )
    if files:
        subject += (
            "\nFiles attached to this object, staged under inputs/ "
            "(open them with run_python inspect_file): " + json.dumps(files)
        )
    goal_text = (goal or "").strip()
    question = f"Goal:\n{goal_text}\n\n{subject}" if goal_text else subject
    return f"{question}\n\n{_HOW_THE_RUN_ENDS}"


#: Said by the runner, not left to each task's goal. Agents that had verified
#: their findings ended the run on a rejected report ("the tool rejected my
#: quotes, so nothing was submitted"), and the run then wrote nothing.
_HOW_THE_RUN_ENDS = (
    "How this run ends: call report_operation_result with what you established. Only an "
    "accepted call counts; the run writes nothing and fails without one. When a call is "
    "rejected, nothing was recorded, and its error lists every problem with its field path: "
    "fix all of them and call again with the complete report. Keep correcting until a call is "
    "accepted rather than ending on a rejection. If you could not establish anything, still "
    "call it and say so in the fields the schema offers."
)


_REPORT_STILL_POSSIBLE = (
    "Call report_operation_result now with everything you established. If part of the work is "
    "unfinished, finish what you can first, then report what you verified and say in the fields "
    "the schema offers what is missing or partial: a partial report that says so is useful, and "
    "no report writes nothing. If you established nothing, still report and say so. Do not end "
    "this turn until a call is accepted."
)
#: The runner's follow-up for an agent that ended without ever reporting.
_REPORT_NEVER_MADE = (
    "Automated follow-up from the runner: you ended without calling report_operation_result, "
    "so this run would write nothing and fail. " + _REPORT_STILL_POSSIBLE
)
#: The runner's follow-up for an agent that ended on a rejected report.
_REPORT_AFTER_REJECTION = (
    "Automated follow-up from the runner: your last report_operation_result call was rejected "
    "and nothing was recorded, so this run would write nothing and fail. A rejection is not the "
    "end of the run: its error lists every problem with its field path. Fix all of them in the "
    "report (for example cut a quote to the allowed length, or give null for a field that allows "
    "it) and call again with the complete report, keeping every fact that was not at fault. "
    + _REPORT_STILL_POSSIBLE
)


__all__ = ["invoke_agent_task_for_operation", "missing_report_prompt"]
