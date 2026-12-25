"""Registry-driven workspace materialization dispatch."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, Optional

from sqlmodel import Session

from backend.core.registry import (
    WorkspaceMaterializationMode,
    WorkspaceMaterializationRequest,
    WorkspaceMaterializationResult,
    get_workspace_module_by_kind,
)
from backend.modules.assets import AssetKind


class WorkspaceMaterializationError(Exception):
    """Base error for registry-driven workspace materialization."""


class WorkspaceMaterializationNotFoundError(WorkspaceMaterializationError):
    """Raised when the workspace kind or target is not registered."""


class WorkspaceMaterializationModeError(WorkspaceMaterializationError):
    """Raised when a target mode is unsupported for the target asset kind."""


class WorkspaceMaterializationConflictError(WorkspaceMaterializationError):
    """Raised when the target changed since the workspace last saw it.

    The caller refreshes the workspace from the target and retries; API
    surfaces map this to 409.
    """


def materialize_workspace(
    session: Session,
    *,
    workspace_kind: str,
    workspace_id: uuid.UUID,
    actor_id: Optional[uuid.UUID],
    target_asset_kind: AssetKind,
    target_mode: WorkspaceMaterializationMode | None = None,
    target_asset_id: Optional[uuid.UUID] = None,
    workspace_version_id: Optional[uuid.UUID] = None,
    options: Mapping[str, Any] | None = None,
) -> WorkspaceMaterializationResult:
    """Execute a registered workspace materializer.

    This is the polymorphic entry point behind the manual
    materialization UI. Materializers register here so the API, agents,
    and pipeline nodes share one contract.
    """

    module = get_workspace_module_by_kind(workspace_kind)
    if module is None:
        raise WorkspaceMaterializationNotFoundError(
            f"Workspace kind {workspace_kind!r} is not registered"
        )
    target = module.materialization_target_for(target_asset_kind)
    if target is None:
        raise WorkspaceMaterializationNotFoundError(
            f"{workspace_kind!r} cannot materialize {target_asset_kind.value!r}"
        )
    mode = target_mode or target.default_mode
    if mode not in target.modes:
        raise WorkspaceMaterializationModeError(
            f"{workspace_kind!r} cannot materialize {target_asset_kind.value!r} "
            f"with mode {mode!r}; supported modes: {sorted(target.modes)}"
        )
    if module.materializer_factory is None:
        raise WorkspaceMaterializationNotFoundError(
            f"{workspace_kind!r} declares {target_asset_kind.value!r} materialization "
            "but has no registry materializer"
        )
    materializer = module.materializer_factory()
    request = WorkspaceMaterializationRequest(
        workspace_kind=workspace_kind,
        workspace_id=workspace_id,
        actor_id=actor_id,
        target_asset_kind=target_asset_kind,
        target_mode=mode,
        target_asset_id=target_asset_id,
        workspace_version_id=workspace_version_id,
        options=options or {},
    )
    return materializer(session, request)


__all__ = [
    "WorkspaceMaterializationConflictError",
    "WorkspaceMaterializationError",
    "WorkspaceMaterializationModeError",
    "WorkspaceMaterializationNotFoundError",
    "materialize_workspace",
]
