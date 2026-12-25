"""Public facade for agent workspace capabilities."""

# ruff: noqa: F401

from __future__ import annotations

from backend.core.agent.workspace_capabilities.contracts import (
    SnapshotSummarizer,
    TabSummary,
    WorkspaceCapability,
    WorkspaceFactory,
)
from backend.core.agent.workspace_capabilities.factories import (
    _create_default_document_workspace,
    _create_default_network,
    _create_default_spreadsheet,
    _make_default_factory,
)
from backend.core.agent.workspace_capabilities.lookup import (
    all_workspace_capabilities,
    get_capability_by_kind,
    get_capability_by_type,
    validate_workspace_capabilities,
    workspace_context_key_names,
    workspace_types,
)
from backend.core.agent.workspace_capabilities.summaries import (
    _summarize_document_workspace,
    _summarize_network,
    _summarize_spreadsheet,
    _summarize_transform,
)

__all__ = [
    "SnapshotSummarizer",
    "TabSummary",
    "WorkspaceCapability",
    "WorkspaceFactory",
    "all_workspace_capabilities",
    "get_capability_by_kind",
    "get_capability_by_type",
    "validate_workspace_capabilities",
    "workspace_context_key_names",
    "workspace_types",
]
