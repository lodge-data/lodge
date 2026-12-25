"""Which AI one person has connected to a project.

The setup checklist's "agent" step belongs to the person reading it: a
teammate's connection does not connect yours. Each kind is a bounded
existence check on that person's own rows:

- ``chat_assistant``: a live connection through Lodge's MCP sign-in (an
  OAuth grant this person approved). Live means the authorization code was
  redeemed, the grant is not revoked, its current access key is not revoked,
  and it still holds an unused, unexpired refresh token. The grant covers the
  project when it is limited to it, or tenant-wide in the project's tenant.
- ``coding_agent``: an API key this person created for themselves that names
  this project and still authenticates: not revoked, not frozen, not past its
  expiry or rotation grace (the rules ``credential_is_current`` applies per
  request, with ``is_expired``'s boundary). Access keys minted for MCP sign-ins
  are excluded: they count through their grant.
- ``built_in``: a conversation this person started in the project with
  Lodge's built-in agent, holding at least one message they wrote. Agent-node
  transcripts and conversations created through an API key do not count.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import exists, or_
from sqlmodel import Session, col, select

from backend.models.access.api_keys import ApiKey
from backend.models.access.oauth import OAuthGrant, OAuthRefreshToken
from backend.models.agent_engagements import AGENT_CHOICES
from backend.models.communications.conversations import Conversation, Message
from backend.models.projects.projects import Project


def exists_any(session: Session, statement) -> bool:
    """Whether ``statement`` returns at least one row, reading at most one."""

    return session.exec(statement.limit(1)).first() is not None


def _has_live_mcp_grant(
    session: Session, *, project: Project, user_id: uuid.UUID, now: datetime
) -> bool:
    covers_project = col(OAuthGrant.project_id) == project.id
    if project.tenant_id is not None:
        covers_project = or_(
            covers_project,
            (col(OAuthGrant.project_id).is_(None))
            & (col(OAuthGrant.tenant_id) == project.tenant_id),
        )
    live_refresh = exists().where(
        col(OAuthRefreshToken.grant_id) == OAuthGrant.id,
        col(OAuthRefreshToken.used_at).is_(None),
        col(OAuthRefreshToken.expires_at) > now,
    )
    return exists_any(
        session,
        select(OAuthGrant.id)
        .join(ApiKey, col(ApiKey.id) == col(OAuthGrant.access_key_id))
        .where(
            col(OAuthGrant.user_id) == user_id,
            covers_project,
            col(OAuthGrant.code_used_at).is_not(None),
            col(OAuthGrant.revoked_at).is_(None),
            col(ApiKey.revoked_at).is_(None),
            live_refresh,
        ),
    )


def _has_own_project_key(
    session: Session, *, project: Project, user_id: uuid.UUID, now: datetime
) -> bool:
    minted_for_mcp = exists().where(col(OAuthGrant.access_key_id) == ApiKey.id)
    return exists_any(
        session,
        select(ApiKey.id).where(
            col(ApiKey.user_id) == user_id,
            col(ApiKey.created_by) == user_id,
            col(ApiKey.revoked_at).is_(None),
            or_(col(ApiKey.rate_limit_per_minute).is_(None), col(ApiKey.rate_limit_per_minute) > 0),
            or_(col(ApiKey.expires_at).is_(None), col(ApiKey.expires_at) > now),
            or_(
                col(ApiKey.rotation_grace_until).is_(None),
                col(ApiKey.rotation_grace_until) > now,
            ),
            col(ApiKey.project_ids).contains([str(project.id)]),
            ~minted_for_mcp,
        ),
    )


def _has_used_built_in_agent(session: Session, *, project: Project, user_id: uuid.UUID) -> bool:
    wrote_a_message = exists().where(
        col(Message.conversation_id) == Conversation.id, col(Message.role) == "user"
    )
    return exists_any(
        session,
        select(Conversation.id).where(
            col(Conversation.project_id) == project.id,
            col(Conversation.user_id) == user_id,
            col(Conversation.visible_in_chat_list).is_(True),
            col(Conversation.origin_api_key_ids) == [],
            wrote_a_message,
        ),
    )


def connected_agents(
    session: Session, *, project: Project, user_id: Optional[uuid.UUID]
) -> list[str]:
    """Every kind of AI ``user_id`` has connected to ``project``, in choice order.

    ``None`` (a caller that is not a person, such as a service account) has
    connected nothing.
    """

    if user_id is None:
        return []
    now = datetime.now(timezone.utc)
    found = {
        "built_in": _has_used_built_in_agent(session, project=project, user_id=user_id),
        "coding_agent": _has_own_project_key(session, project=project, user_id=user_id, now=now),
        "chat_assistant": _has_live_mcp_grant(session, project=project, user_id=user_id, now=now),
    }
    return [choice for choice in AGENT_CHOICES if found[choice]]


__all__ = ["connected_agents", "exists_any"]
