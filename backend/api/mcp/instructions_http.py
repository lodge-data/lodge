"""Read-only HTTP endpoint serving Lodge's canonical agent instructions.

Mirrors the MCP ``get_lodge_instructions`` tool from the exact same source
(``backend.api.mcp.guidance``) so the CLI and HTTP integrations cannot drift
from the canonical operating docs or MCP guidance.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.mcp.guidance import default_instructions, topic_instructions, topic_names
from backend.core.auth.base import AuthUser

router = APIRouter(tags=["agent-instructions"])


class AgentInstructionsRead(BaseModel):
    topic: Optional[str] = None
    available_topics: list[str]
    markdown: str


@router.get(
    "/agent-instructions",
    response_model=AgentInstructionsRead,
    operation_id="get_agent_instructions",
    summary="Read Lodge's canonical operating instructions for coding agents and the CLI",
)
def get_agent_instructions(
    topic: Optional[str] = Query(
        default=None,
        description=(
            "Optional focused topic (for example 'apps', 'ontology', 'branches', "
            "'access', 'library', 'platform', 'ui', 'learn'). Omit for the default guide."
        ),
    ),
    _user: AuthUser = Depends(get_current_user),
) -> AgentInstructionsRead:
    topics = topic_names()
    if topic is None or not topic.strip():
        return AgentInstructionsRead(
            topic=None,
            available_topics=topics,
            markdown=default_instructions(),
        )
    normalized = topic.strip()
    try:
        markdown = topic_instructions(normalized)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return AgentInstructionsRead(
        topic=normalized,
        available_topics=topics,
        markdown=markdown,
    )


__all__ = ["AgentInstructionsRead", "router"]
