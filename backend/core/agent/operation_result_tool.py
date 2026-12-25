"""The tool an operation's agent task reports its findings through.

Bound to one executing operation run. Its input schema IS that operation
type's ``parameter_schema``, so the agent is shown the exact fields the
operation declares and nothing else, and the values it reports are validated
and applied by the same machinery an operator's input goes through.

This is deliberately the ONLY write channel offered to an operation-driven
agent task. The alternative -- handing it the governed-operation tools and
letting it write through those -- puts the operation's real effects outside
the ``effect_schema`` that is supposed to declare them, so the action's
definition stops describing what running it does.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.provenance import provenance_marker, record_agent_action
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations.agent_result import record_agent_operation_result
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.output_review import review_agent_output

_FALLBACK_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}
_AFTER_REJECTION = (
    "Nothing was recorded. Correct every problem listed in error (shorten or re-cut a value "
    "that is too long, add a missing field, remove a duplicate), then call "
    "report_operation_result again with the complete report. This run writes nothing and "
    "fails unless a report is accepted, so do not end the task until one is."
)


class ReportOperationResultTool(Tool):
    """Report the values this operation run was dispatched to establish."""

    def __init__(
        self,
        session_factory: Any,
        project_id: uuid.UUID,
        *,
        run_id: uuid.UUID,
        user_id: uuid.UUID | None = None,
        auth_user: Any = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._run_id = run_id
        self._user_id = user_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "report_operation_result"

    def search_hint(self) -> str | None:
        return "report the findings of the operation this run is executing"

    def _operation_type(self, session: Any) -> OntologyOperationTypeDefinition | None:
        run = session.get(OntologyOperationRun, self._run_id)
        if run is None:
            return None
        return session.get(OntologyOperationTypeDefinition, run.operation_type_id)

    def schema(self) -> dict:
        with self._session_factory() as session:
            operation_type = self._operation_type(session)
            declared = (operation_type.parameter_schema if operation_type else None) or {}
            reviewed = operation_type is not None and review_agent_output(operation_type)
            label = (
                operation_type.display_name or operation_type.name
                if operation_type
                else "this operation"
            )
        input_schema = (
            dict(declared) if isinstance(declared, dict) and declared else dict(_FALLBACK_SCHEMA)
        )
        input_schema.setdefault("type", "object")
        return {
            "name": self.name(),
            "description": (
                f"Report what you established for {label}. These fields are the operation's "
                "declared parameters; the operation applies them to the target object itself "
                + (
                    "after a person reviews and approves what you report"
                    if reviewed
                    else "once you report them"
                )
                + ", so do not try to write them any other way. Report every "
                "field you could establish, in ONE call. Omit a field you could not establish "
                "rather than guessing a value for it: an omitted field leaves whatever the "
                "object already holds untouched, while a guessed one is indistinguishable from "
                "a real reading. Report null only when you mean the object should be cleared. "
                "A rejected call records nothing. Its error lists every problem with its field "
                "path (for example facts[3].quote); fix all of them and call again with the "
                "complete report, not only the corrected parts. The run writes nothing unless "
                "one call is accepted, so never end on a rejection. If you established "
                "nothing, still call this tool and say so in the fields the schema offers."
            ),
            "parameters": input_schema,
        }

    def is_read_only(self) -> bool:
        return False

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return "ontology_operation"

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        fields = sorted(str(k) for k in (tool_input or {}))
        return ToolPreview(
            summary=(
                f"Report {len(fields)} value(s) for this operation run, which applies them "
                "to its target object (after review when the operation requires it)"
            ),
            subject=f"operation run {self._run_id}",
            details=[(name, str((tool_input or {}).get(name))[:200]) for name in fields],
        )

    async def execute(self, tool_input: dict) -> Any:
        context = self._invocation_context
        if context is None or getattr(context, "conversation_id", None) is None:
            # Checked before the session, not after. The loop's provenance gate
            # replaces the result string on an uncited mutation, but it cannot
            # undo a commit -- reporting first and failing the gate afterwards
            # would durably record values the model was told were rejected.
            return {
                "error": (
                    "report_operation_result ran without an agent conversation context, so "
                    "the report cannot be recorded as provenance. Nothing was reported."
                )
            }
        return await asyncio.to_thread(self._execute_sync, tool_input)

    def _execute_sync(self, tool_input: dict) -> Any:
        values = {k: v for k, v in (tool_input or {}).items()}
        with self._session_factory() as session:
            run = session.get(OntologyOperationRun, self._run_id)
            if run is None or run.project_id != self._project_id:
                return {"error": "this operation run is unavailable"}
            operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
            if operation_type is None:
                return {"error": "the operation type for this run is unavailable"}
            try:
                changed = record_agent_operation_result(
                    session,
                    run=run,
                    operation_type=operation_type,
                    values=values,
                )
            except OperationValidationError as exc:
                # Handed back rather than raised: the agent can correct the
                # values and report again within the same run. Said outright,
                # because the loop marks invalid arguments retryable=false
                # (an identical call cannot pass) and agents read that as
                # "give up": runs ended on a rejection with verified
                # facts in hand.
                return {
                    "error": str(exc),
                    "error_kind": "invalid_args",
                    "retryable": False,
                    "recorded": False,
                    "next_step": _AFTER_REJECTION,
                }
            recorded = record_agent_action(
                session,
                context=self._invocation_context,
                target_kind=AssetKind.ENTITY,
                target_id=run.target_entity_id,
                action="report_operation_result",
                tenant_id=run.tenant_id,
                user_id=self._user_id,
                extra={
                    "operation_run_id": str(run.id),
                    "operation_type": operation_type.name,
                    "reported": sorted(str(k) for k in values),
                },
            )
            session.commit()
            return provenance_marker(
                {
                    "ok": True,
                    "operation": operation_type.name,
                    "reported": sorted(str(k) for k in values),
                    "changed": changed,
                },
                records=1 if recorded else 0,
            )


__all__ = ["ReportOperationResultTool"]
