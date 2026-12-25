"""Read-only query tools that inspect workspace state.

These tools let the LLM see what the user is currently looking at
without mutating anything. They complement the control tools by
providing awareness of the current workspace configuration.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.contracts import Tool
from backend.core.agent.network_workspace.node_size import pane_node_size


class QueryNetworkWorkspaceTool(Tool):
    """Return the current network workspace state.

    Reads the latest assistant message's ``metadata_json["workspace_state"]``
    so the LLM knows what filters, selections, and layout the user sees
    before issuing ``control_network_workspace`` commands.
    """

    def __init__(self, conversation_id: uuid.UUID, session_factory) -> None:
        self._conversation_id = conversation_id
        self._session_factory = session_factory

    def name(self) -> str:
        return "query_network_workspace"

    def schema(self) -> dict:
        return {
            "name": "query_network_workspace",
            "description": (
                "Read the current state of the network workspace the user "
                "is viewing. Returns filter settings, selections, node/edge "
                "counts, and visual parameters. Use this before calling "
                "control_network_workspace so you know what you are changing."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
            },
        }

    def _execute_sync(self, tool_input: dict) -> Any:
        from sqlmodel import col, select

        from backend.models.communications.conversations import Message

        with self._session_factory() as session:
            last_msg = session.exec(
                select(Message)
                .where(
                    Message.conversation_id == self._conversation_id,
                    Message.role == "assistant",
                )
                .order_by(col(Message.created_at).desc())
                .limit(1)
            ).first()

            if last_msg is None:
                return {"is_open": False}

            meta = last_msg.metadata_json or {}
            ws = meta.get("workspace_state")
            if not ws or not isinstance(ws, dict):
                return {"is_open": False}

            # Panes written before the multi-center change stored only the
            # singular key; normalize so the agent reads one shape back
            # regardless of when the pane was last saved.
            centers = ws.get("center_entity_ids") or (
                [ws["center_entity_id"]] if ws.get("center_entity_id") else []
            )
            # Return the fields that control_network_workspace accepts, plus
            # read-only counters so the LLM has full situational awareness.
            return {
                "is_open": True,
                "entity_types": ws.get("entity_types", []),
                "relationship_types": ws.get("relationship_types", []),
                "min_mention_count": ws.get("min_mention_count", 1),
                "max_nodes": ws.get("max_nodes", 500),
                "center_entity_ids": centers,
                "center_entity_id": centers[0] if centers else None,
                "hops": ws.get("hops", 1),
                "node_size": pane_node_size(ws),
                "color_mode": ws.get("color_mode", "entity_type"),
                "selected_entity_id": ws.get("selected_entity_id"),
                "node_count": ws.get("node_count", 0),
                "edge_count": ws.get("edge_count", 0),
            }

    async def execute(self, tool_input: dict) -> Any:
        import asyncio

        return await asyncio.to_thread(self._execute_sync, tool_input)

    def is_read_only(self) -> bool:
        return True
