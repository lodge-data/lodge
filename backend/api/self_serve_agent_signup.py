"""Where a person without a Lodge account signs up when an AI app asks them to connect.

Claude, ChatGPT, Cursor and other MCP clients send a person to Lodge's sign-in
page to approve a connection. Someone new to Lodge has no account there yet, so
the sign-in page asks this route whether the deployment offers self-serve
signup and, when it does, links to the signup page with the starting use case
for AI-app signups already chosen. A deployment without self-serve signup (every
customer-hosted one) answers ``null`` and the sign-in page shows no signup link.
"""

from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter
from pydantic import BaseModel

from backend.config import settings

router = APIRouter(prefix="/self-serve", tags=["self-serve"])

AGENT_SIGNUP_SOURCE = "ai-agent"


class AgentSignupLink(BaseModel):
    url: str | None


def agent_signup_url() -> str | None:
    if not settings.self_serve_enabled:
        return None
    params = {"utm_source": AGENT_SIGNUP_SOURCE}
    use_case = settings.self_serve_agent_signup_use_case
    if use_case and use_case in settings.self_serve_use_case_templates:
        params["use_case"] = use_case
    base = settings.self_serve_signup_public_url
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}{urlencode(params)}"


@router.get("/agent-signup", response_model=AgentSignupLink)
def agent_signup_link() -> AgentSignupLink:
    """The signup link for a person an AI app sent to sign in, or ``null`` without signup."""

    return AgentSignupLink(url=agent_signup_url())


__all__ = ["AGENT_SIGNUP_SOURCE", "agent_signup_url", "router"]
