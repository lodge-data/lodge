"""Agent control tool for governed ontology operation runs.

Split out of ``ontology_operation_tools.py`` to keep that module under the
hand-authored size limit. The propose tool stayed there; this is the decision
half -- list, inspect, approve, cancel, execute.

``mutation_kind`` is action-aware: ``list`` and ``inspect`` are pure reads and
classify as such, because the agent loop demands a provenance marker from
anything outside ``permissions.UNGATED`` and would otherwise reject a read as
a mutation without lineage.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent import permissions
from backend.core.agent.agent_disclosure import agent_hidden_ids
from backend.core.agent.contracts import Tool
from backend.core.agent.ontology_operation_inspection import (
    inspect_operation_run,
    inspect_operation_runs,
    run_target_ids,
)
from backend.core.agent.ontology_operation_tools import (
    _LIST_DEFAULT_LIMIT,
    _LIST_MAX_LIMIT,
    _missing_context_error,
    _uuid_input,
)
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.provenance import provenance_marker, record_agent_action
from backend.core.agent.tool_previews import ontology_operation_control_preview
from backend.core.authz.capabilities import Capability
from backend.core.authz.resolver import resolve_project_authz
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.ontology_operations import OPERATION_RUN_STATUSES

#: The capability each decision requires, matching the REST run routes.
_ACTION_CAPABILITIES: dict[str, str] = {
    "approve": Capability.OPERATION_RUN_APPROVE.value,
    "cancel": Capability.OPERATION_RUN_CANCEL.value,
    "execute": Capability.OPERATION_RUN_EXECUTE.value,
}


class ControlOntologyOperationTool(Tool):
    """List, inspect, approve, cancel, or execute an ontology operation run.

    Deliberately declares no ``delegation_capabilities``: deciding a run is the
    agent acting for a human approver, which a tenant withholds by withholding
    ``agent.tool.write``. Each action is additionally checked against its own
    ``operation.run.*`` capability below.
    """

    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID | None = None,
        auth_user: Any | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "control_ontology_operation"

    def search_hint(self) -> str | None:
        return (
            "review, approve, cancel, execute, or check the status of pending "
            "proposals and governed change requests; approval queue"
        )

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "List, inspect, approve, cancel, or execute ontology operation runs. Execution "
                "is guarded by the operation type policy and the run state. The applied "
                "action is recorded as agent-action provenance on the run; evidence "
                "citations were attached when the run was proposed. Use action='list' "
                "to find runs, including stale non-terminal ones blocking a target's "
                "next operation; it needs no operation_run_id. Use action='inspect' "
                "to read one run's result, error, progress, and cancellation state. "
                "A run in pending_output_review holds values an agent reported; a "
                "person decides those in Lodge, so action='approve' and "
                "action='cancel' refuse it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "operation_run_id": {
                        "type": "string",
                        "description": (
                            "Ontology operation run id. Required for inspect, approve, "
                            "cancel, and execute; ignored by list."
                        ),
                    },
                    "action": {
                        "type": "string",
                        "enum": ["list", "inspect", "approve", "cancel", "execute"],
                        "description": (
                            "Control action to apply. Execution always runs the real "
                            "path; runs proposed inside a project branch stay "
                            "scoped to that branch automatically."
                        ),
                    },
                    "status": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": list(OPERATION_RUN_STATUSES),
                        },
                        "description": (
                            "list only: restrict to these statuses. Defaults to the "
                            "non-terminal set (draft, pending_approval, approved, "
                            "pending_output_review, "
                            "executing), which is what blocks a target."
                        ),
                    },
                    "target_entity_id": {
                        "type": "string",
                        "description": "list only: restrict to runs against this entity.",
                    },
                    "operation_type_id": {
                        "type": "string",
                        "description": "list only: restrict to runs of this operation type.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": (
                            f"list only: maximum runs to return "
                            f"(default {_LIST_DEFAULT_LIMIT}, max {_LIST_MAX_LIMIT})."
                        ),
                    },
                },
                "required": ["action"],
            },
        }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # ``list`` is a pure read and must classify as one. The loop demands a
        # provenance marker from anything not in permissions.UNGATED, so a
        # read reporting the tool's mutating kind would be rejected as a
        # mutation without lineage, and would also raise an approval prompt
        # for enumerating rows.
        if str(tool_input.get("action") or "") in {"list", "inspect"}:
            return permissions.READ
        return "ontology_operation"

    def _list_runs(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Enumerate operation runs across every branch of the project.

        Read-only, so it takes no provenance marker and no conversation
        context. Deliberately unscoped by branch and it reports each run's
        ``project_branch_id``: the point of the action is to find a stale
        non-terminal run blocking a target's next operation, and such a run
        is frequently recorded in a branch the caller is not checked out
        into. Every returned id is actionable by cancel, which re-enters the
        run's own checkout to apply the transition.
        """
        from sqlmodel import col, select

        from backend.models.knowledge.ontology_operations import (
            OPEN_RUN_STATUSES,
            OntologyOperationRun,
        )
        from backend.models.projects.projects import Project
        from backend.modules.ontology.entity_survivors import ids_answering_for

        raw_statuses = tool_input.get("status")
        if raw_statuses is None:
            statuses: tuple[str, ...] = OPEN_RUN_STATUSES
        else:
            if not isinstance(raw_statuses, list):
                return {"ok": False, "error": "status must be an array of status names"}
            unknown = [s for s in raw_statuses if s not in OPERATION_RUN_STATUSES]
            if unknown:
                return {
                    "ok": False,
                    "error": (
                        f"unknown status {unknown[0]!r}; valid statuses are "
                        f"{', '.join(OPERATION_RUN_STATUSES)}"
                    ),
                }
            statuses = tuple(raw_statuses)
        if not statuses:
            return {"ok": False, "error": "status must name at least one status"}

        try:
            limit = int(tool_input.get("limit") or _LIST_DEFAULT_LIMIT)
        except (TypeError, ValueError):
            return {"ok": False, "error": "limit must be an integer"}
        limit = max(1, min(limit, _LIST_MAX_LIMIT))

        target_entity_id = (
            _uuid_input(tool_input.get("target_entity_id"), "target_entity_id")
            if tool_input.get("target_entity_id")
            else None
        )
        operation_type_id = (
            _uuid_input(tool_input.get("operation_type_id"), "operation_type_id")
            if tool_input.get("operation_type_id")
            else None
        )

        with self._session_factory() as session:
            # Resolve capabilities once, instead of narrowing the resolver's set
            # down to a role name and widening it straight back out again. That
            # round trip is lossless only while nothing but built-in roles can be
            # granted: a custom role holding part of a grade would come back as
            # the weaker role, or as nothing at all.
            authz = resolve_project_authz(
                session,
                self._project_id,
                self._auth_user or self._user_id or "",
            )
            if authz is None:
                return {"ok": False, "error": "project access denied"}
            if Capability.OPERATION_RUN_READ.value not in authz.capabilities:
                return {"ok": False, "error": "operation run read access denied"}
            project = session.get(Project, self._project_id)
            if project is None:
                return {"ok": False, "error": "project not found"}
            statement = (
                select(OntologyOperationRun)
                .where(col(OntologyOperationRun.project_id) == self._project_id)
                .where(col(OntologyOperationRun.status).in_(statuses))
            )
            # Branch scoping is deliberately bypassed here, so the tenant
            # predicate the ORM boundary would otherwise carry has to be
            # stated explicitly. list_operation_runs applies the same filter.
            if project.tenant_id is None:
                statement = statement.where(col(OntologyOperationRun.tenant_id).is_(None))
            else:
                statement = statement.where(
                    col(OntologyOperationRun.tenant_id) == project.tenant_id
                )
            if target_entity_id is not None:
                # Runs stay on the entity they targeted; an entity's list also
                # holds the runs of the merged members it shows.
                statement = statement.where(
                    col(OntologyOperationRun.target_entity_id).in_(
                        ids_answering_for(session, entity_id=target_entity_id)
                    )
                )
            if operation_type_id is not None:
                statement = statement.where(
                    col(OntologyOperationRun.operation_type_id) == operation_type_id
                )
            statement = statement.order_by(
                col(OntologyOperationRun.created_at).desc(),
                col(OntologyOperationRun.id),
            ).limit(limit + 1)
            rows = list(
                session.exec(statement.execution_options(include_all_project_branches=True)).all()
            )
            truncated = len(rows) > limit
            rows = rows[:limit]
            return {
                "ok": True,
                "operation_runs": inspect_operation_runs(session, rows),
                "count": len(rows),
                "truncated": truncated,
                "statuses": list(statuses),
            }

    def _execute_sync(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        from backend.modules.assets import AssetKind
        from backend.modules.ontology.operations import (
            OperationPolicyError,
            OperationValidationError,
            approve_operation_run,
            cancel_operation_run,
            execute_operation_run,
        )
        from backend.modules.ontology.operations.approver_policy import (
            proposer_may_withdraw,
            run_approver,
        )
        from backend.modules.ontology.operations.output_review import AGENT_CALLER
        from backend.modules.ontology.operations.run_scope import (
            in_recorded_scope,
            load_operation_run,
            persist_recorded_failure,
        )

        action = str(tool_input.get("action") or "")
        if action not in {"list", "inspect", "approve", "cancel", "execute"}:
            return {
                "ok": False,
                "error": "action must be list, inspect, approve, cancel, or execute",
            }
        if action == "list":
            return self._list_runs(tool_input)
        run_id = _uuid_input(tool_input.get("operation_run_id"), "operation_run_id")
        context = self._invocation_context
        if action != "inspect" and (context is None or context.conversation_id is None):
            return {"ok": False, "error": _missing_context_error(self.name())}

        with self._session_factory() as session:
            # Resolve capabilities once, instead of narrowing the resolver's set
            # down to a role name and widening it straight back out again. That
            # round trip is lossless only while nothing but built-in roles can be
            # granted: a custom role holding part of a grade would come back as
            # the weaker role, or as nothing at all.
            authz = resolve_project_authz(
                session,
                self._project_id,
                self._auth_user or self._user_id or "",
            )
            caller_capabilities = authz.capabilities if authz is not None else frozenset()
            if authz is None:
                return {"ok": False, "error": "project access denied"}
            if (
                action == "inspect"
                and Capability.OPERATION_RUN_READ.value not in authz.capabilities
            ):
                return {"ok": False, "error": "operation run read access denied"}
            # Cross-branch by id on purpose: the run is then mutated inside its
            # own recorded checkout. A branch-scoped lookup here reported "not
            # found" for runs the operator could see listed.
            run = load_operation_run(session, run_id, project_id=self._project_id)
            action_capability = _ACTION_CAPABILITIES.get(action)
            # Withdrawing the user's own pending proposal needs no cancel grant,
            # exactly as on the REST cancel route.
            proposer_withdrawal = (
                action == "cancel"
                and action_capability not in caller_capabilities
                and run is not None
                and proposer_may_withdraw(
                    session, run, user_id=self._user_id, capabilities=caller_capabilities
                )
            )
            if (
                action_capability is not None
                and action_capability not in caller_capabilities
                and not proposer_withdrawal
            ):
                return {
                    "ok": False,
                    "error": (
                        f"{action} requires the {action_capability} capability, which "
                        "this user does not hold. The run was not changed."
                    ),
                }
            if run is None:
                return {"ok": False, "error": "operation run not found"}
            if action == "inspect":
                return {
                    "ok": True,
                    "operation_run": inspect_operation_run(session, run),
                }
            if agent_hidden_ids(session, self._project_id, AssetKind.ENTITY, run_target_ids(run)):
                return {"ok": False, "error": "operation run not found"}
            # The operation type's approver_roles and allow_self_approval apply
            # to the agent exactly as to the REST routes: it decides as its user.
            approver = run_approver(session, authz, self._auth_user or self._user_id or "")
            try:
                if action == "approve":
                    # An agent never decides an agent's held output, checked
                    # under the row lock so a run parked after this read is
                    # still refused.
                    updated = approve_operation_run(
                        session,
                        run=run,
                        actor_id=self._user_id,
                        caller_capabilities=caller_capabilities,
                        approver=approver,
                        automated_caller=AGENT_CALLER,
                    )
                elif action == "cancel":
                    updated = cancel_operation_run(
                        session,
                        run=run,
                        actor_id=self._user_id,
                        caller_capabilities=caller_capabilities,
                        approver=approver,
                        automated_caller=AGENT_CALLER,
                        proposer_withdrawal=proposer_withdrawal,
                    )
                else:
                    updated = execute_operation_run(
                        session,
                        run=run,
                        actor_id=self._user_id,
                        caller_capabilities=caller_capabilities,
                    )
            except (OperationPolicyError, OperationValidationError) as exc:
                persist_recorded_failure(session, run)
                return {"ok": False, "error": str(exc)}
            except Exception as exc:  # noqa: BLE001 - reported, not swallowed
                persist_recorded_failure(session, run)
                return {"ok": False, "error": str(exc)}
            assert context is not None
            action_recorded = in_recorded_scope(
                updated,
                lambda: record_agent_action(
                    session,
                    context=context,
                    target_kind=AssetKind.ONTOLOGY_OPERATION,
                    target_id=updated.id,
                    action=f"{action}_operation",
                    tenant_id=updated.tenant_id,
                    user_id=self._user_id,
                    extra={"status": updated.status},
                ),
                session=session,
            )
            # Commit expires ORM attributes. Keep both commit and refresh in
            # the owning checkout or the exact-branch read filter makes the
            # just-updated row disappear as soon as control returns to Main.
            with project_branch_scope(updated.project_branch_id):
                session.commit()
                session.refresh(updated)
            return provenance_marker(
                {
                    "ok": True,
                    "operation_run": inspect_operation_run(session, updated),
                },
                records=1 if action_recorded else 0,
            )

    async def execute(self, tool_input: dict) -> Any:
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        action = str(tool_input.get("action") or "").strip().lower()
        run_id = tool_input.get("operation_run_id")
        if action in {"list", "inspect"} or not isinstance(run_id, str):
            return ontology_operation_control_preview(tool_input)
        try:
            parsed_run_id = uuid.UUID(run_id)
        except ValueError:
            return ontology_operation_control_preview(tool_input)

        from sqlmodel import col, select

        from backend.models.knowledge.entities import Entity
        from backend.models.knowledge.ontology_operations import (
            OntologyOperationRun,
            OntologyOperationTypeDefinition,
        )
        from backend.models.projects.projects import Project

        details = None
        with self._session_factory() as session:
            if (
                resolve_project_authz(
                    session,
                    self._project_id,
                    self._auth_user or self._user_id or "",
                )
                is not None
            ):
                project = session.get(Project, self._project_id)
                statement = (
                    select(OntologyOperationRun)
                    .where(col(OntologyOperationRun.id) == parsed_run_id)
                    .where(col(OntologyOperationRun.project_id) == self._project_id)
                )
                if project is not None and project.tenant_id is None:
                    statement = statement.where(col(OntologyOperationRun.tenant_id).is_(None))
                elif project is not None:
                    statement = statement.where(
                        col(OntologyOperationRun.tenant_id) == project.tenant_id
                    )
                run = session.exec(
                    statement.execution_options(include_all_project_branches=True)
                ).first()
                if run is not None:
                    operation_type = session.get(
                        OntologyOperationTypeDefinition, run.operation_type_id
                    )
                    target = session.get(Entity, run.target_entity_id)
                    if (
                        operation_type is not None
                        and target is not None
                        and operation_type.project_id == self._project_id
                        and target.project_id == self._project_id
                    ):
                        details = {
                            "operation_type_id": str(operation_type.id),
                            "operation_display_name": operation_type.display_name,
                            "target_entity_id": str(target.id),
                            "target_display_name": target.canonical_name,
                            "parameters": run.parameters,
                            "source_refs": run.source_refs,
                        }
        return ontology_operation_control_preview(tool_input, run_details=details)
