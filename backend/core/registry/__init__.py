"""Workspace module registry.

Workspaces are repeatable extension points: each new workspace type must
wire into a fixed surface area (model, table, gallery, hub page,
snapshot, agent capability/tools, publishing, snapshot resolver, state
schema). Hand-wiring across many files is the source of drift — a new
workspace can ship without a hub page or without a control tool and
nothing fails.

This package is the single source of truth. :class:`WorkspaceModule`
extends :class:`AssetModule` (in :mod:`backend.modules.assets.types`)
with workspace-only fields. The macro test in
``backend/tests/contracts/registry/test_workspace_module_contract.py`` walks every registered
module and fails CI if any required wiring is missing.
"""

from backend.core.registry.modules import (
    ControlToolFactory,
    QueryToolFactory,
    SnapshotRecorder,
    StateSchema,
    ToolContext,
    WorkspaceMaterializationMode,
    WorkspaceMaterializationRequest,
    WorkspaceMaterializationResult,
    WorkspaceMaterializationTarget,
    WorkspaceMaterializer,
    WorkspaceMaterializerFactory,
    WorkspaceModule,
    all_workspace_modules,
    get_workspace_module_by_kind,
    get_workspace_module_by_type,
)

__all__ = [
    "ControlToolFactory",
    "QueryToolFactory",
    "SnapshotRecorder",
    "StateSchema",
    "ToolContext",
    "WorkspaceMaterializationMode",
    "WorkspaceMaterializationRequest",
    "WorkspaceMaterializationResult",
    "WorkspaceMaterializationTarget",
    "WorkspaceMaterializer",
    "WorkspaceMaterializerFactory",
    "WorkspaceModule",
    "all_workspace_modules",
    "get_workspace_module_by_kind",
    "get_workspace_module_by_type",
]
