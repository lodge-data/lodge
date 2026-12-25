"""Payload shaping and conversation asset attachment."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.agent_project_assets import load_agent_project_assets
from backend.core.agent.workflow_automation.generation_helpers import _dict_if_present
from backend.models.projects.projects import Project


def _payload_has_generation_nodes(
    payload: dict[str, Any],
    functions_payload: list[Any],
    agent_nodes_payload: list[Any],
) -> bool:
    return bool(
        functions_payload
        or agent_nodes_payload
        or payload.get("connector_nodes")
        or payload.get("analytics_nodes")
        or payload.get("ontology_nodes")
        or payload.get("writeback_nodes")
    )


def _workflow_context_assets(
    session,
    *,
    project: Project,
    conversation_id: uuid.UUID,
) -> list[dict[str, Any]]:
    return [
        asset
        for asset in load_agent_project_assets(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            conversation_id=conversation_id,
        )
        if _implicit_workflow_input_asset(asset)
    ]


def _implicit_workflow_input_asset(asset: dict[str, Any]) -> bool:
    if asset.get("asset_kind") == "workflow_automation":
        return False
    metadata = _dict_if_present(asset.get("metadata"))
    if metadata.get("agent_generated") is True and asset.get("asset_kind") == "file":
        return False
    return True


def _attach_conversation_assets_to_agent_node(
    spec: dict[str, Any],
    assets: list[dict[str, Any]],
) -> None:
    if isinstance(spec.get("input_assets"), list) and spec["input_assets"]:
        return
    if assets:
        spec["input_assets"] = assets


def _attach_conversation_assets_to_function_node(
    spec: dict[str, Any],
    assets: list[dict[str, Any]],
) -> None:
    if isinstance(spec.get("input_assets"), list) and spec["input_assets"]:
        return
    if assets:
        spec["input_assets"] = assets
