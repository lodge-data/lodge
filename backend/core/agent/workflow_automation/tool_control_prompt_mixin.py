"""Operator-prompt intent and agent-task-mutation guard mixin for the control tool."""

from __future__ import annotations

from typing import Any

from sqlmodel import col, select

from backend.core.agent.workflow_automation.contract import workflow_blocker
from backend.core.agent.workflow_automation.tool_control_base import _WorkflowAutomationControlState
from backend.models.communications.conversations import Message


class _WorkflowAutomationPromptIntentMixin(_WorkflowAutomationControlState):
    def _managed_pipeline_agent_task_mutation_blocker(
        self,
        action: str,
    ) -> dict[str, Any] | None:
        with self._session_factory() as session:
            messages = session.exec(
                select(Message)
                .where(Message.conversation_id == self._conversation_id)
                .where(Message.role == "user")
                .order_by(col(Message.created_at).desc())
                .limit(5)
            ).all()
        for message in messages:
            metadata = message.metadata_json or {}
            if (
                isinstance(metadata, dict)
                and metadata.get("source") == "managed_pipeline_agent_task"
            ):
                return workflow_blocker(
                    "Pipeline test-run agent tasks cannot mutate "
                    f"pipelines with action={action}. Produce task outputs from the "
                    "current workflow inputs instead."
                )
        return None
