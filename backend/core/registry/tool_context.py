"""Carrier object passed to workspace module tool factories.

Each :class:`WorkspaceModule` declares ``query_tool_factory`` and zero
or more ``control_tool_factories``. Both are called with a
:class:`ToolContext` and return either a tool instance or ``None`` if
the project state doesn't warrant the tool (e.g. no entities yet, no
authenticated user). Bundling the parameters in a frozen dataclass
keeps factory signatures uniform and lets ``build_tool_registry``
drive workspace-owned registrations from a loop instead of inlining
each one.

Cross-domain tools (search, list documents, ontology, exec sql, etc.)
remain inline in ``build_tool_registry`` — they aren't owned by any
workspace, so they don't need this carrier.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Optional

if TYPE_CHECKING:
    from backend.core.auth.base import AuthUser


@dataclass(frozen=True, kw_only=True)
class ToolContext:
    project_id: uuid.UUID
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    session_factory: Callable[[], Any]
    auth_user: Optional["AuthUser"] = None
    active_workspace_id: Optional[str] = None
    active_workspace_kind: Optional[str] = None
    entity_count: int = 0
    tables_meta: tuple[dict, ...] = ()

    def fallback_workspace_id_for(self, workspace_kind: str) -> Optional[str]:
        """Return the active workspace id when its kind matches, else None.

        Workspace control tools default their target to the workspace
        currently rendered in the UI when present; cross-workspace
        agent calls fall back to None so the tool's own validation
        triggers a clear error rather than silently acting on the wrong
        workspace.
        """
        if self.active_workspace_kind == workspace_kind:
            return self.active_workspace_id
        return None
