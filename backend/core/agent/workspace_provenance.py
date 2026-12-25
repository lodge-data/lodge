"""Shared provenance recording for workspace control tools.

Every workspace control tool records the same two-record recipe when it
mutates a definition through its anchor workspace: a conversation
``agent_action`` edge, plus a ``direct_generation`` record for
definition-producing actions. Kept in one place so record counting and
traceability semantics cannot drift between workspace kinds.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.provenance import record_agent_action, record_direct_generation
from backend.modules.assets import AssetKind


def record_workspace_action(
    session,
    *,
    context: AgentInvocationContext | None,
    target_kind: AssetKind,
    workspace,
    action: str,
    user_id: uuid.UUID | None,
    target_locator: dict[str, Any] | None = None,
    origin_class: str = "action_only",
    mark_type: str = "action",
    traceability: str = "exact",
    extra: dict[str, Any] | None = None,
) -> int:
    emitted = record_agent_action(
        session,
        context=context,
        target_kind=target_kind,
        target_id=workspace.id,
        action=action,
        tenant_id=workspace.tenant_id,
        user_id=user_id,
        target_locator=target_locator,
        origin_class=origin_class,
        mark_type=mark_type,
        traceability=traceability,
        extra=extra,
    )
    return 1 if emitted else 0


def record_workspace_definition_generation(
    session,
    *,
    context: AgentInvocationContext | None,
    target_kind: AssetKind,
    workspace,
    action: str,
    definition_kind: str,
    target_locator: dict[str, Any],
    user_id: uuid.UUID | None,
) -> int:
    action_records = record_workspace_action(
        session,
        context=context,
        target_kind=target_kind,
        workspace=workspace,
        action=action,
        user_id=user_id,
        target_locator=target_locator,
        traceability="whole_asset",
        extra={"definition_kind": definition_kind},
    )
    generated = record_direct_generation(
        session,
        context=context,
        target_kind=target_kind,
        target_id=workspace.id,
        action=action,
        tenant_id=workspace.tenant_id,
        user_id=user_id,
        target_locator=target_locator,
        traceability="whole_asset",
        extra={"definition_kind": definition_kind},
    )
    return action_records + (1 if generated else 0)


__all__ = ["record_workspace_action", "record_workspace_definition_generation"]
