"""Agent-task creation and output-contract normalization for generated workflows."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.agent.workflow_automation.function_payload import (
    dict_or_empty,
    interface_schema,
)
from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.models.automation import WorkflowAgentTask
from backend.modules.project_branches.copy_on_write import ensure_working_copy


def _create_agent_task_from_payload(
    session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    spec: dict[str, Any],
    index: int,
) -> WorkflowAgentTask:
    name = str(spec.get("name") or "").strip()
    goal_prompt = str(spec.get("goal_prompt") or "").strip()
    if not name:
        raise ValueError(f"agent_nodes[{index}].name is required")
    if not goal_prompt:
        raise ValueError(f"agent_nodes[{index}].goal_prompt is required")
    name = _unique_active_agent_task_name(session, project_id=project_id, name=name)
    tool_policy = dict_or_empty(spec.get("tool_policy"))
    output_contract = _normalized_agent_output_contract(spec, index=index)
    if not output_contract:
        output_contract = {"deliverable": name, "verification": "agent reports completion"}
    # Use the agent-authored goal_prompt verbatim. It is a complete, durable
    # operating instruction (see the agent_nodes goal_prompt schema); the raw
    # operator chat turn must not overwrite it.
    #
    # Always draft: the spec is LLM-authored, so honoring any approval flag
    # from it would let the agent (or a prompt injection in ingested content)
    # self-authorize an autonomous task. Approval comes from the operator -
    # activation approves the drafts a definition references, and the
    # agent-task approve endpoint covers the rest.
    task = WorkflowAgentTask(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=current_project_branch_id(),
        name=name,
        description=spec.get("description"),
        goal_prompt=goal_prompt,
        tool_policy=tool_policy,
        input_schema=interface_schema(spec.get("input_schema"), "input_schema"),
        output_contract=output_contract,
        stop_condition=str(spec.get("stop_condition") or "").strip() or None,
        created_by=actor_id,
    )
    session.add(task)
    session.flush()
    if current_project_branch_id() is not None:
        from backend.modules.project_branches.branches import record_branch_change

        record_branch_change(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            resource_kind="agent_task",
            resource_id=task.id,
            display_name=task.name,
            actor_id=actor_id,
        )
    return task


def _normalized_agent_output_contract(spec: dict[str, Any], *, index: int) -> dict[str, Any]:
    output_contract = dict_or_empty(spec.get("output_contract"))
    if "acceptance_criteria" in output_contract:
        raw_criteria = output_contract["acceptance_criteria"]
        if raw_criteria and not _agent_task_outputs_document(output_contract):
            raise ValueError(
                f"agent_nodes[{index}].output_contract.acceptance_criteria "
                "supports DOCX structural checks only and requires "
                "asset_kind='file', 'document', or 'document_workspace'; "
                "for table, ontology, or action tasks, set acceptance_criteria=[] "
                "and enforce completion with a deterministic validation operation "
                "and stop_condition"
            )
        # Runtime gate contract: validate/normalize at authoring time so an
        # unevaluable criterion (unknown kind, missing section selector or
        # threshold, invalid regex) surfaces as a repairable blocker the
        # generating agent can fix, never as a run-time gate failure.
        from backend.modules.managed_pipelines.agent_task_acceptance_criteria import (
            normalized_acceptance_criteria,
        )

        try:
            output_contract["acceptance_criteria"] = normalized_acceptance_criteria(
                output_contract["acceptance_criteria"]
            )
        except ValueError as exc:
            raise ValueError(f"agent_nodes[{index}].output_contract.{exc}") from exc
    if not _agent_task_outputs_document(output_contract):
        return output_contract
    output_contract.setdefault("asset_kind", "file")
    output_contract.setdefault("downloadable", True)
    output_contract["requires_citations"] = True
    output_contract["requires_provenance"] = True
    output_contract.setdefault(
        "structure_policy",
        (
            "identify the requested Lodge deliverable from all context; follow any "
            "attached template, example, prior output, filing, workbook, form, schema, "
            "or dataset when present; otherwise infer the appropriate professional "
            "structure for that deliverable from the operator request and project evidence"
        ),
    )
    output_contract.setdefault(
        "evidence_policy",
        (
            "use Lodge project evidence, cite factual claims, and state missing "
            "evidence instead of fabricating"
        ),
    )
    output_contract.setdefault(
        "completion_policy",
        "finish the deliverable to the depth required by the business task before checkpointing",
    )
    output_contract.setdefault(
        "verification",
        (
            "downloadable file created with appropriate structure, citations, "
            "and provenance for factual claims"
        ),
    )
    return output_contract


def _agent_task_outputs_document(
    output_contract: dict[str, Any],
) -> bool:
    asset_kind = str(output_contract.get("asset_kind") or "")
    return asset_kind in {"document", "document_workspace", "file"}


def _unique_active_agent_task_name(
    session,
    *,
    project_id: uuid.UUID,
    name: str,
    exclude_task_id: uuid.UUID | None = None,
) -> str:
    stmt = (
        select(WorkflowAgentTask.name)
        .where(WorkflowAgentTask.project_id == project_id)
        .where(col(WorkflowAgentTask.archived_at).is_(None))
        .where(branch_scope_clause(WorkflowAgentTask))
        .where(WorkflowAgentTask.name.startswith(name))
    )
    if exclude_task_id is not None:
        # Renaming a task in place must not collide with its own current name.
        stmt = stmt.where(col(WorkflowAgentTask.id) != exclude_task_id)
    existing_names = set(session.exec(stmt).all())
    if name not in existing_names:
        return name
    for suffix in range(2, 1000):
        candidate = f"{name} ({suffix})"
        if candidate not in existing_names:
            return candidate
    return f"{name} ({uuid.uuid4().hex[:8]})"


def _reuse_agent_task_from_payload(
    session,
    *,
    project_id: uuid.UUID,
    task_id: str,
    actor_id: uuid.UUID,
    spec: dict[str, Any],
    index: int,
) -> WorkflowAgentTask | None:
    """Update the agent task a step is already bound to, in place.

    Returns ``None`` when the bound task cannot be reused (missing, archived,
    or belongs to another project), so the caller falls back to creating one.

    Approval survives a cosmetic edit and is withdrawn by a material one. The
    agent must never be able to widen what an approved autonomous task does
    (prompt, tools, or output contract) without the operator re-approving, so
    those three fields are the material set; renames and description edits are
    not. This mirrors the existing agent-edit consent rule for workspace
    objects rather than inventing a second policy.
    """
    try:
        task_uuid = uuid.UUID(task_id)
    except (TypeError, ValueError):
        return None
    task = visible_scoped_row_or_none(session, WorkflowAgentTask, task_uuid)
    if task is None or task.project_id != project_id or task.archived_at is not None:
        return None
    scope = current_project_branch_id()
    if scope is not None and task.project_branch_id not in (None, scope):
        return None

    name = str(spec.get("name") or "").strip()
    goal_prompt = str(spec.get("goal_prompt") or "").strip()
    if not name:
        raise ValueError(f"agent_nodes[{index}].name is required")
    if not goal_prompt:
        raise ValueError(f"agent_nodes[{index}].goal_prompt is required")

    tool_policy = dict_or_empty(spec.get("tool_policy"))
    output_contract = _normalized_agent_output_contract(spec, index=index)
    if not output_contract:
        output_contract = {"deliverable": name, "verification": "agent reports completion"}

    # Regenerating a step bound to a Main-owned task used to bail out here and
    # create a second task instead. That fork was invisible to merge: two rows
    # with no logical link, colliding on the active-name unique key the moment
    # the branch merged. Take the working copy the agent-task API route already
    # takes so the branch edits its own row and merge can promote it.
    task = ensure_working_copy(
        session,
        task,
        resource_kind="agent_task",
        display_name=task.name,
        actor_id=actor_id,
    )

    if name != task.name:
        task.name = _unique_active_agent_task_name(
            session, project_id=project_id, name=name, exclude_task_id=task.id
        )
    task.description = spec.get("description")
    task.goal_prompt = goal_prompt
    task.tool_policy = tool_policy
    task.input_schema = interface_schema(spec.get("input_schema"), "input_schema")
    task.output_contract = output_contract
    task.stop_condition = str(spec.get("stop_condition") or "").strip() or None
    session.add(task)
    return task
