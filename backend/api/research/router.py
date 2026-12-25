"""Research agent endpoint facade."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter

from backend.api.research.context import (
    WorkspaceTabsContext,
    _build_active_full_state,
    _conversation_workspace_context,
    _workspace_types_for_tool_manifest,
)
from backend.api.research.contracts import (
    ConversationLoadPayload,
    ConversationSeedPayload,
    CreateConversationRequest,
    FromArtifactRequest,
    FromWorkspaceRequest,
    ResearchCapabilities,
    StreamRequest,
)
from backend.api.research.conversations import (
    create_conversation,
    list_conversations,
    update_conversation,
)
from backend.api.research.conversations import router as conversation_router
from backend.api.research.message_helpers import (
    _load_full_messages,
    _load_message_for_owner,
    _maybe_update_title,
    _save_message,
    _save_turn_messages,
)
from backend.api.research.messages import (
    delete_conversation,
    get_conversation_messages,
    truncate_after_message,
)
from backend.api.research.messages import router as message_router
from backend.api.research.seed import (
    _resolve_workspace_seed,
    create_conversation_from_artifact,
    create_conversation_from_workspace,
    get_conversation_seed,
)
from backend.api.research.seed import router as seed_router
from backend.api.research.stream import research_capabilities, stream_research
from backend.api.research.stream import router as stream_router
from backend.api.research.tabs import (
    _bump_and_repack_positions,
    _list_open_tabs,
    _load_conversation_for_owner,
    _tabs_state,
    close_conversation_tab,
    list_conversation_tabs,
    open_conversation_tab,
    reorder_conversation_tabs,
    set_active_conversation_tab,
)
from backend.api.research.tabs import router as tabs_router

router = APIRouter()
for route in (
    stream_router,
    conversation_router,
    seed_router,
    message_router,
    tabs_router,
):
    router.include_router(route, prefix="/research", tags=["research"])

_embedder: Any | None = None
_vectors: Any | None = None
_session_factory: Callable[[], Any] | None = None


def set_research_providers(embedder, vectors, session_factory):
    global _embedder, _vectors, _session_factory
    _embedder = embedder
    _vectors = vectors
    _session_factory = session_factory


__all__ = [
    "ConversationLoadPayload",
    "ConversationSeedPayload",
    "CreateConversationRequest",
    "FromArtifactRequest",
    "FromWorkspaceRequest",
    "ResearchCapabilities",
    "StreamRequest",
    "WorkspaceTabsContext",
    "_build_active_full_state",
    "_bump_and_repack_positions",
    "_conversation_workspace_context",
    "_embedder",
    "_list_open_tabs",
    "_load_conversation_for_owner",
    "_load_full_messages",
    "_load_message_for_owner",
    "_maybe_update_title",
    "_resolve_workspace_seed",
    "_save_message",
    "_save_turn_messages",
    "_session_factory",
    "_tabs_state",
    "_vectors",
    "_workspace_types_for_tool_manifest",
    "close_conversation_tab",
    "create_conversation",
    "create_conversation_from_artifact",
    "create_conversation_from_workspace",
    "delete_conversation",
    "get_conversation_messages",
    "get_conversation_seed",
    "list_conversation_tabs",
    "list_conversations",
    "open_conversation_tab",
    "reorder_conversation_tabs",
    "research_capabilities",
    "router",
    "set_active_conversation_tab",
    "set_research_providers",
    "stream_research",
    "truncate_after_message",
    "update_conversation",
]
