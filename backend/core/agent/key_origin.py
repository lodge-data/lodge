"""API-key origin for agent work: recording it on a chat, and the merge gate.

An agent can merge a branch with ``control_project_branch``. When the work it is
doing was started through an API key, directly (a chat request made with the
key) or indirectly (a goal continuation, agent task, pipeline run or operation
the key started), every key in that chain must hold ``merge:branches``, read
live. Work with no key behind it, a signed-in person's chat or an automation
they created, merges exactly as before.
"""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.auth.api_key_origin import add_api_key_origin, current_api_key_origin
from backend.core.auth.base import AuthUser
from backend.core.auth.scopes import BRANCH_MERGE_ORIGIN_DENIED
from backend.models.communications.conversations import Conversation
from backend.modules.api_keys.merge_grant import keys_without_branch_merge


def adopt_conversation_api_key_origin(
    session: Session, *, conversation_id: uuid.UUID, auth_user: AuthUser
) -> None:
    """Record a chat request's key on its conversation, then run under the full chain.

    Called for every chat turn. A turn made with an API key adds the key to the
    conversation; every turn, including a goal continuation that runs with no
    key of its own, then carries the conversation's keys as the ambient origin,
    so anything the agent starts (an agent task, a run, an operation) records
    them too and a merge it asks for is checked against them.
    """

    conversation = session.get(Conversation, conversation_id)
    if conversation is None:
        return
    if auth_user.api_key_id is not None:
        keys = sorted({*conversation.origin_api_key_ids, str(auth_user.api_key_id)})
        if keys != list(conversation.origin_api_key_ids):
            conversation.origin_api_key_ids = keys
            session.add(conversation)
            session.commit()
    add_api_key_origin(conversation.origin_api_key_ids)


def agent_merge_requested_via(
    session: Session,
    *,
    conversation_id: uuid.UUID | None,
    auth_user: AuthUser | None,
    user_id: uuid.UUID,
) -> dict[str, object] | None:
    """The audit record for an agent merge, or ``None`` when no key is behind it.

    Raises ``ValueError`` with the operator-facing refusal when a key in the
    chain cannot merge.
    """

    chain = set(current_api_key_origin())
    if auth_user is not None and auth_user.api_key_id is not None:
        chain.add(str(auth_user.api_key_id))
    if conversation_id is not None:
        # Conversations belong to a person, not a branch (the conversation
        # plane), so this reads the same from inside the checked-out branch.
        conversation = session.get(Conversation, conversation_id)
        chain.update(conversation.origin_api_key_ids if conversation is not None else [])
    if not chain:
        return None
    if keys_without_branch_merge(session, chain):
        raise ValueError(BRANCH_MERGE_ORIGIN_DENIED)
    return {
        "channel": "agent",
        "api_key_ids": sorted(chain),
        # The agent acts as this user; the keys name who started the work.
        "actor_id": str(user_id),
    }


__all__ = ["adopt_conversation_api_key_origin", "agent_merge_requested_via"]
