"""Shared typed base for the WorkflowAutomationControlTool action mixins.

The control tool's action handlers are split across cohesive mixins
(schedule, patch, run, prompt-intent). Each reads instance state that is
assigned in ``WorkflowAutomationControlTool.__init__``; this base declares
those attributes so the mixin method bodies type-check in isolation. It holds
no logic and no ``__init__`` -- the concrete values are always supplied by the
composed tool.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.auth.base import AuthUser


class _WorkflowAutomationControlState:
    _session_factory: Any
    _project_id: uuid.UUID
    _conversation_id: uuid.UUID
    _auth_user: AuthUser
    _fallback_workspace_id: str | None
