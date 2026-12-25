"""Lookup helpers for workspace capabilities."""

from __future__ import annotations

from backend.core.agent.workspace_capabilities.contracts import WorkspaceCapability
from backend.core.agent.workspace_capabilities.registry import _CAPABILITIES

_BY_TYPE = {cap.workspace_type: cap for cap in _CAPABILITIES}
_BY_KIND = {cap.workspace_kind: cap for cap in _CAPABILITIES}


def validate_workspace_capabilities() -> None:
    seen_types: set[str] = set()
    seen_kinds: set[str] = set()
    for cap in _CAPABILITIES:
        cap.validate()
        if cap.workspace_type in seen_types:
            raise RuntimeError(f"Duplicate workspace_type: {cap.workspace_type}")
        if cap.workspace_kind in seen_kinds:
            raise RuntimeError(f"Duplicate workspace_kind: {cap.workspace_kind}")
        seen_types.add(cap.workspace_type)
        seen_kinds.add(cap.workspace_kind)


validate_workspace_capabilities()


def all_workspace_capabilities() -> tuple[WorkspaceCapability, ...]:
    return _CAPABILITIES


def workspace_types() -> list[str]:
    return [cap.workspace_type for cap in _CAPABILITIES]


def workspace_context_key_names() -> tuple[str, ...]:
    keys: set[str] = {"workspace_type", "workspace_kind", "workspace_id"}
    for cap in _CAPABILITIES:
        keys.update(cap.context_keys)
    return tuple(sorted(keys))


def get_capability_by_type(workspace_type: str) -> WorkspaceCapability | None:
    return _BY_TYPE.get(workspace_type)


def get_capability_by_kind(workspace_kind: str) -> WorkspaceCapability | None:
    return _BY_KIND.get(workspace_kind)


__all__ = [
    "all_workspace_capabilities",
    "get_capability_by_kind",
    "get_capability_by_type",
    "validate_workspace_capabilities",
    "workspace_context_key_names",
    "workspace_types",
]
