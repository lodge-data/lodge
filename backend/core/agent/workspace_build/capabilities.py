"""Compact and on-demand build capability discovery."""

from __future__ import annotations

from typing import Any

from backend.core.agent.workspace_capabilities import get_capability_by_kind
from backend.core.agent.workspace_capabilities.build import (
    all_build_control_capabilities,
    get_build_control_capability,
)
from backend.core.registry import all_workspace_modules


def list_build_capabilities(tool_input: dict[str, Any] | None = None) -> dict[str, Any]:
    """List workspace capabilities, full detail for one kind on request.

    Every capability in full runs past the per-tool-result character
    budget, so an unfiltered detailed listing was silently truncated and
    the tail never reached the model. Default to compact rows (enough to
    choose) and return the full guidance only for a requested
    ``workspace_kind``.
    """
    requested_kind = None
    if isinstance(tool_input, dict):
        raw_control_tool = tool_input.get("control_tool")
        if isinstance(raw_control_tool, str) and raw_control_tool.strip():
            control_tool = raw_control_tool.strip()
            capability = get_build_control_capability(control_tool)
            if capability is None:
                return {"error": f"Unknown control_tool: {control_tool}"}
            return {"capabilities": [capability.as_dict()]}
        raw_kind = tool_input.get("workspace_kind")
        if isinstance(raw_kind, str) and raw_kind.strip():
            requested_kind = raw_kind.strip()
    if requested_kind is not None:
        for module in all_workspace_modules():
            if module.workspace_kind != requested_kind or not module.chat_seedable:
                continue
            cap = get_capability_by_kind(requested_kind)
            if cap is None:
                break
            return {
                "capabilities": [
                    {
                        "workspace_kind": requested_kind,
                        "control_guidance": cap.control_guidance,
                        "command_shape": cap.command_shape,
                        "completion_rule": cap.completion_guidance,
                        "cautions": list(cap.cautions),
                    }
                ]
            }
        return {"error": f"Unknown workspace_kind: {requested_kind}"}
    capabilities: list[dict[str, Any]] = []
    for module in all_workspace_modules():
        cap = get_capability_by_kind(module.workspace_kind)
        if cap is None or not module.is_workspace or not module.chat_seedable:
            continue
        entry: dict[str, Any] = {
            "label": module.display_name,
            "workspace_kind": module.workspace_kind,
            "workspace_type": module.workspace_type,
            "creatable": module.creatable,
            "default_create_supported": bool(cap.create_default_workspace is not None),
            "query_tools": list(cap.query_tool_names),
            "control_tools": list(cap.control_tool_names),
        }
        capabilities.append(entry)
    for capability in all_build_control_capabilities():
        # Their full guidance is already in the system prompt's capability
        # registry, so repeating it here would spend ~5.9K characters of
        # the result budget on text the model already has.
        capabilities.append(
            {
                "label": capability.label,
                "capability_kind": capability.capability_kind,
                "control_tool": capability.control_tool,
            }
        )
    payload: dict[str, Any] = {
        "render_hint": "workspace_build_capabilities",
        "capabilities": capabilities,
    }
    payload["detail_hint"] = (
        "Pass workspace_kind or control_tool to get its complete guidance, "
        "command shape, completion rule, and cautions."
    )
    return payload
