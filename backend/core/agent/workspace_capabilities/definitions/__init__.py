"""Workspace capability definition groups."""

from backend.core.agent.workspace_capabilities.definitions.app import APP_WORKSPACE_CAPABILITY
from backend.core.agent.workspace_capabilities.definitions.ontology import (
    ONTOLOGY_WORKSPACE_CAPABILITY,
)
from backend.core.agent.workspace_capabilities.definitions.workflow_automation import (
    WORKFLOW_AUTOMATION_CAPABILITY,
)

__all__ = [
    "APP_WORKSPACE_CAPABILITY",
    "ONTOLOGY_WORKSPACE_CAPABILITY",
    "WORKFLOW_AUTOMATION_CAPABILITY",
]
