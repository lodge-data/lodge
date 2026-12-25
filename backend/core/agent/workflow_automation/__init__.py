"""Workflow automation tools for the research agent."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.core.agent.workflow_automation.tool import (
        QueryWorkflowAutomationTool,
        WorkflowAutomationControlTool,
    )

__all__ = ["QueryWorkflowAutomationTool", "WorkflowAutomationControlTool"]


def __getattr__(name: str):
    if name in __all__:
        from backend.core.agent.workflow_automation.tool import (
            QueryWorkflowAutomationTool,
            WorkflowAutomationControlTool,
        )

        return {
            "QueryWorkflowAutomationTool": QueryWorkflowAutomationTool,
            "WorkflowAutomationControlTool": WorkflowAutomationControlTool,
        }[name]
    raise AttributeError(name)
