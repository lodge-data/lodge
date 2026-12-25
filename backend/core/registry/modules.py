"""WorkspaceModule contract and registry helpers.

:class:`WorkspaceModule` extends :class:`AssetModule` with the integration
surfaces every workspace type must satisfy:

- ``capability`` — agent prompt + tool wiring (None for non-agent
  workspaces such as publication)
- ``state_schema`` — Pydantic model that validates the snapshot JSONB
  blob; placeholder schemas exist for every workspace until per-field
  validation is wired up
- ``project_resolver`` — callable that turns ``(session, workspace_id,
  user) -> project_id`` after verifying access; replaces the if-chain
  in ``backend.api.workspaces.snapshots._resolve_workspace_project``
- ``publish_adapter_factory`` / ``snapshot_recorder`` — lazy callables
  consumed by ``backend.core.publishing``; the lazy form keeps the
  registry import-cycle-free even though the implementations live
  in packages that themselves import from ``backend.modules.assets``
- ``hub_page_key`` / ``badge_color`` — public manifest fields the
  frontend consumes via the manifest endpoint

Lookup helpers index workspace modules by ``workspace_type`` (the agent
capability id) and ``workspace_kind`` (the snapshot/conversation
polymorphism discriminator).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Literal, Optional

from backend.core.registry.resolvers import (
    PUBLISH_CHECKPOINT_LABEL,
    ProjectResolver,
    make_project_resolver,
)
from backend.core.registry.tool_context import ToolContext
from backend.modules.assets.types import AssetKind, AssetModule

# Re-exported so workspace registration files can pull everything they
# need from one import line.
__all__ = [
    "ControlToolFactory",
    "EmbedContentExtractor",
    "WorkspaceMaterializationMode",
    "WorkspaceMaterializationRequest",
    "WorkspaceMaterializationResult",
    "WorkspaceMaterializationTarget",
    "WorkspaceMaterializer",
    "WorkspaceMaterializerFactory",
    "PUBLISH_CHECKPOINT_LABEL",
    "ProjectResolver",
    "PublishAdapterFactory",
    "QueryToolFactory",
    "SnapshotRecorder",
    "StateSchema",
    "ToolContext",
    "WorkspaceModule",
    "all_workspace_modules",
    "get_workspace_module_by_kind",
    "get_workspace_module_by_type",
    "make_project_resolver",
]

if TYPE_CHECKING:
    from pydantic import BaseModel
    from sqlmodel import Session

    from backend.core.agent.contracts import Tool
    from backend.core.agent.workspace_capabilities import WorkspaceCapability
    from backend.core.publishing.base import PublishAdapter
    from backend.models.assets.versions import AssetVersion


PublishAdapterFactory = Callable[[], "PublishAdapter"]
SnapshotRecorder = Callable[["Session", uuid.UUID, Optional[uuid.UUID]], "AssetVersion"]
StateSchema = type["BaseModel"]
QueryToolFactory = Callable[[ToolContext], Optional["Tool"]]
ControlToolFactory = Callable[[ToolContext], Optional["Tool"]]
EmbedContentExtractor = Callable[[dict[str, Any]], Optional[dict[str, Any]]]
WorkspaceMaterializationMode = Literal["commit_existing", "create_asset"]


@dataclass(frozen=True, kw_only=True)
class WorkspaceMaterializationRequest:
    """Runtime request for a workspace materializer.

    ``commit_existing`` means "write a new commit/version/transaction
    onto an already-bound primitive asset." ``create_asset`` means
    "publish the workspace's current state as a new primitive asset."
    """

    workspace_kind: str
    workspace_id: uuid.UUID
    actor_id: Optional[uuid.UUID]
    target_asset_kind: AssetKind
    target_mode: WorkspaceMaterializationMode
    target_asset_id: Optional[uuid.UUID] = None
    workspace_version_id: Optional[uuid.UUID] = None
    options: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class WorkspaceMaterializationResult:
    """Normalized result returned by workspace materializers."""

    asset_kind: AssetKind
    asset_id: uuid.UUID
    target_mode: WorkspaceMaterializationMode
    transaction_id: Optional[uuid.UUID] = None
    workspace_version_id: Optional[uuid.UUID] = None
    materialization_id: Optional[uuid.UUID] = None
    event_id: Optional[uuid.UUID] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


WorkspaceMaterializer = Callable[
    ["Session", WorkspaceMaterializationRequest],
    WorkspaceMaterializationResult,
]
WorkspaceMaterializerFactory = Callable[[], WorkspaceMaterializer]


@dataclass(frozen=True, kw_only=True)
class WorkspaceMaterializationTarget:
    """One primitive-asset materialization surface a workspace supports."""

    asset_kind: AssetKind
    modes: frozenset[WorkspaceMaterializationMode]
    default_mode: WorkspaceMaterializationMode
    label: str
    description: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.modes:
            raise ValueError("WorkspaceMaterializationTarget.modes must not be empty")
        if self.default_mode not in self.modes:
            raise ValueError("WorkspaceMaterializationTarget.default_mode must be in modes")
        if not self.label:
            raise ValueError("WorkspaceMaterializationTarget.label must not be empty")


@dataclass(frozen=True, kw_only=True)
class WorkspaceModule(AssetModule):
    """Workspace metadata + integration callables.

    Every field except those defaulted is required at registration
    time. Macro tests verify that registered modules cross-link cleanly
    with the other registries (capabilities, publish adapters,
    snapshot kinds).

    ``publish_adapter_factory`` is a *factory* (callable returning the
    adapter) rather than the adapter itself, so importing this registry
    does not transitively eager-load the publishing package. The same
    is true for ``snapshot_recorder`` — the factory pattern keeps the
    registry usable from inside :mod:`backend.modules.assets` (whose
    package init must complete before publishing/versions can import
    ``AssetKind``).
    """

    workspace_kind: str
    workspace_type: str
    capability: Optional["WorkspaceCapability"] = None
    consumed_asset_kinds: frozenset[AssetKind] = field(default_factory=frozenset)
    produced_asset_kinds: frozenset[AssetKind] = field(default_factory=frozenset)
    mutating: bool = False
    materialization_targets: tuple[WorkspaceMaterializationTarget, ...] = ()
    materializer_factory: Optional[WorkspaceMaterializerFactory] = None
    state_schema: StateSchema
    project_resolver: ProjectResolver
    publish_adapter_factory: Optional[PublishAdapterFactory] = None
    embed_content_extractor: Optional[EmbedContentExtractor] = None
    snapshot_recorder: Optional[SnapshotRecorder] = None
    query_tool_factory: Optional[QueryToolFactory] = None
    control_tool_factories: tuple[ControlToolFactory, ...] = ()
    hub_page_key: str
    badge_color: str = "slate"
    tab_name: Optional[str] = None
    chat_seedable: bool = True
    is_workspace: bool = True

    def materialization_target_for(
        self,
        asset_kind: AssetKind,
    ) -> WorkspaceMaterializationTarget | None:
        """Return the declared materialization target for ``asset_kind``."""

        for target in self.materialization_targets:
            if target.asset_kind == asset_kind:
                return target
        return None


# Cached views computed on first access. The asset registry is a
# module-level constant so caching is safe — the import-cycle break
# (lazy ``from backend.modules.assets.registry import all_kinds`` inside
# the function) only happens once.
_WORKSPACE_MODULES: tuple[WorkspaceModule, ...] | None = None
_BY_TYPE: dict[str, WorkspaceModule] | None = None
_BY_KIND: dict[str, WorkspaceModule] | None = None


def _build_indexes() -> None:
    global _WORKSPACE_MODULES, _BY_TYPE, _BY_KIND
    from backend.modules.assets.registry import all_kinds

    modules = tuple(m for m in all_kinds() if isinstance(m, WorkspaceModule))
    _WORKSPACE_MODULES = modules
    _BY_TYPE = {m.workspace_type: m for m in modules}
    _BY_KIND = {m.workspace_kind: m for m in modules}


def all_workspace_modules() -> tuple[WorkspaceModule, ...]:
    """Return every registered workspace module in declaration order."""
    if _WORKSPACE_MODULES is None:
        _build_indexes()
    if _WORKSPACE_MODULES is None:
        raise RuntimeError("workspace module registry failed to initialize")
    return _WORKSPACE_MODULES


def get_workspace_module_by_type(workspace_type: str) -> WorkspaceModule | None:
    """Look up a workspace module by its agent ``workspace_type``."""
    if _BY_TYPE is None:
        _build_indexes()
    if _BY_TYPE is None:
        raise RuntimeError("workspace module registry type index failed to initialize")
    return _BY_TYPE.get(workspace_type)


def get_workspace_module_by_kind(workspace_kind: str) -> WorkspaceModule | None:
    """Look up a workspace module by its conversation/snapshot ``workspace_kind``."""
    if _BY_KIND is None:
        _build_indexes()
    if _BY_KIND is None:
        raise RuntimeError("workspace module registry kind index failed to initialize")
    return _BY_KIND.get(workspace_kind)
