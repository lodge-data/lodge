"""Prepare new turns or resume saved model history without replaying user input."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlmodel import col, select

from backend.api.deps import get_session
from backend.api.research.contracts import StreamRequest
from backend.api.research.message_helpers import _load_full_messages_and_model_state, _save_message
from backend.api.research.person_clock import person_clock_message
from backend.models.automation import AgentProjectAsset
from backend.models.communications.conversations import Conversation


def prepare_turn_input(
    body: StreamRequest,
    conversation_id: uuid.UUID,
    *,
    resume_checkpoint: bool,
) -> tuple[list[dict], dict[str, Any] | None, uuid.UUID | None]:
    messages, model_state = _load_full_messages_and_model_state(conversation_id)
    if resume_checkpoint:
        if not messages:
            raise HTTPException(status_code=409, detail="There is no saved progress to resume.")
        return messages, model_state, None

    clock = person_clock_message(messages, body.time_zone)
    if clock is not None:
        messages.append(clock)
    messages.append({"role": "user", "content": body.question})
    attachments = _message_attachment_metadata(conversation_id, body.attachment_asset_ids)
    metadata: dict[str, Any] = {"hidden": True} if body.hidden_user_message else {}
    if attachments:
        metadata["attachments"] = attachments
    message_id = _save_message(conversation_id, "user", body.question, metadata=metadata or None)
    return messages, model_state, message_id


def _message_attachment_metadata(
    conversation_id: uuid.UUID,
    asset_link_ids: list[uuid.UUID],
) -> list[dict]:
    if not asset_link_ids:
        return []
    seen: set[uuid.UUID] = set()
    ordered_ids = []
    for asset_link_id in asset_link_ids:
        if asset_link_id in seen:
            continue
        seen.add(asset_link_id)
        ordered_ids.append(asset_link_id)
    with get_session() as session:
        conv = session.get(Conversation, conversation_id)
        if conv is None:
            return []
        assets = session.exec(
            select(AgentProjectAsset)
            .where(AgentProjectAsset.project_id == conv.project_id)
            .where(AgentProjectAsset.conversation_id == conv.id)
            .where(col(AgentProjectAsset.id).in_(ordered_ids))
        ).all()
    by_id = {asset.id: asset for asset in assets}
    result: list[dict] = []
    for asset_link_id in ordered_ids:
        asset = by_id.get(asset_link_id)
        if asset is None:
            continue
        result.append(
            {
                "id": str(asset.id),
                "asset_kind": asset.asset_kind,
                "asset_id": str(asset.asset_id),
                "display_name": asset.display_name,
                "summary": asset.summary,
                "metadata_json": asset.metadata_json or {},
            }
        )
    return result
