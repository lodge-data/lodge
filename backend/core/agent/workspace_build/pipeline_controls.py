"""Compatibility imports for workspace build pipeline controls."""

from backend.core.agent.workflow_automation.generation import generate_workflow
from backend.core.agent.workspace_build.downstream_controls import (
    attach_downstream_transform,
)

__all__ = ["attach_downstream_transform", "generate_workflow"]
