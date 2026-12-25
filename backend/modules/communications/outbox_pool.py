"""Sender-pool configuration and sticky in-thread reply resolution for Outbox."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.connectors.service_state import in_service_clause
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.communications.outbox import OutboxMessage, OutboxSchedule, OutboxSender
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.communications.outbox import (
    active_senders,
    sender_pacing_state,
    sending_connector,
)


@dataclass(frozen=True)
class SenderSpec:
    connector_id: uuid.UUID
    daily_limit: int
    enabled: bool = True
    warmup_enabled: bool = False


def resolve_reply_context(
    session: Session,
    *,
    project: Project,
    recipient: str,
    connector_id: uuid.UUID | None,
    reply_to_message_id: uuid.UUID | None,
    provider_thread_id: str | None,
    in_reply_to: str | None,
    follow_up: bool,
) -> tuple[uuid.UUID | None, str | None, str | None]:
    """Pin the original sending mailbox and thread headers for replies/follow-ups."""
    clean_thread = provider_thread_id.strip() if isinstance(provider_thread_id, str) else None
    clean_thread = clean_thread or None
    clean_reply = in_reply_to.strip() if isinstance(in_reply_to, str) else None
    clean_reply = clean_reply or None

    prior: OutboxMessage | None = None
    if reply_to_message_id is not None:
        prior = session.get(OutboxMessage, (reply_to_message_id, project.id))
        if prior is None or prior.tenant_id != project.tenant_id:
            raise HTTPException(404, "The original sent message was not found in this project.")
        if prior.status != "sent":
            raise HTTPException(409, "You can only reply to a message that has already been sent.")
    elif clean_thread is not None:
        prior = _latest_sent_by_thread(session, project, clean_thread)
    elif follow_up:
        prior = _latest_sent_by_recipient(session, project, recipient)

    resolved_connector = connector_id
    if prior is not None:
        if (
            resolved_connector is not None
            and prior.connector_id is not None
            and resolved_connector != prior.connector_id
        ):
            raise HTTPException(
                422, "Replies and follow-ups must send from the mailbox that started this thread."
            )
        if resolved_connector is None:
            resolved_connector = prior.connector_id
        if clean_thread is None:
            clean_thread = prior.provider_thread_id
        if clean_reply is None:
            clean_reply = prior.rfc_message_id

    if resolved_connector is not None:
        connector = session.exec(
            select(ConnectorConfig).where(
                ConnectorConfig.id == resolved_connector,
                ConnectorConfig.project_id == project.id,
                ConnectorConfig.connector_type == "gmail",
                main_owned_clause(ConnectorConfig),
                in_service_clause(),
                (
                    col(ConnectorConfig.tenant_id).is_(None)
                    if project.tenant_id is None
                    else col(ConnectorConfig.tenant_id) == project.tenant_id
                ),
            )
        ).first()
        if connector is None:
            raise HTTPException(404, "Selected sending mailbox was not found in this project.")

    return resolved_connector, clean_thread, clean_reply


def sync_schedule_senders(
    session: Session,
    *,
    project: Project,
    schedule: OutboxSchedule,
    actor: uuid.UUID,
    senders_input: list[SenderSpec] | None,
    legacy_connector_id: uuid.UUID | None,
    enabled: bool,
    now: datetime,
    verify_connector: Callable[..., ConnectorConfig] = sending_connector,
) -> None:
    """Validate and persist a project's multi-sender Outbox pool."""
    existing_rows = session.exec(
        select(OutboxSender).where(OutboxSender.project_id == project.id)
    ).all()
    existing_by_id = {row.connector_id: row for row in existing_rows}

    if senders_input is not None:
        seen: set[uuid.UUID] = set()
        for spec in senders_input:
            if spec.connector_id in seen:
                raise HTTPException(422, "Each sending mailbox can appear only once in the pool.")
            seen.add(spec.connector_id)

        enabled_specs = [spec for spec in senders_input if spec.enabled]
        if enabled and not enabled_specs:
            raise HTTPException(
                409, "Select at least one connected Gmail account to enable sending."
            )

        verified_ids: list[uuid.UUID] = []
        for spec in senders_input:
            if enabled and spec.enabled:
                try:
                    connector = verify_connector(
                        session, project.id, project.tenant_id, actor, spec.connector_id
                    )
                except EmailDeliveryError:
                    raise HTTPException(
                        409,
                        "Select connected Gmail accounts with sending and scheduled access.",
                    ) from None
                verified_ids.append(connector.id)
            row = existing_by_id.get(spec.connector_id)
            if row is None:
                row = OutboxSender(
                    project_id=project.id,
                    connector_id=spec.connector_id,
                    tenant_id=project.tenant_id,
                    added_by=actor,
                    created_at=now,
                )
            row.enabled = spec.enabled
            row.daily_limit = spec.daily_limit
            if spec.warmup_enabled:
                row.warmup_started_at = row.warmup_started_at or now
            else:
                row.warmup_started_at = None
            session.add(row)

        for cid, stale in existing_by_id.items():
            if cid not in seen:
                session.delete(stale)

        if verified_ids:
            schedule.connector_id = verified_ids[0]
            schedule.enabled_by = actor
        elif enabled_specs:
            schedule.connector_id = enabled_specs[0].connector_id
        else:
            schedule.connector_id = None
        if enabled_specs:
            schedule.daily_limit = min(500, sum(spec.daily_limit for spec in enabled_specs))
        return

    # Legacy single-sender schedule update: keep outbox_senders synchronized.
    if enabled:
        try:
            connector = verify_connector(
                session, project.id, project.tenant_id, actor, legacy_connector_id
            )
        except EmailDeliveryError:
            raise HTTPException(
                409, "Select a connected Gmail account with sending and scheduled access."
            ) from None
        schedule.connector_id = connector.id
        schedule.enabled_by = actor
        row = existing_by_id.get(connector.id)
        if row is None:
            row = OutboxSender(
                project_id=project.id,
                connector_id=connector.id,
                tenant_id=project.tenant_id,
                added_by=actor,
                created_at=now,
            )
        row.enabled = True
        row.daily_limit = schedule.daily_limit
        session.add(row)
        for cid, stale in existing_by_id.items():
            if cid != connector.id:
                session.delete(stale)


def serialize_schedule_with_senders(
    session: Session,
    schedule: OutboxSchedule | None,
    *,
    now: datetime,
    connector_labels: dict[uuid.UUID, str],
) -> dict[str, Any] | None:
    if schedule is None:
        return None
    base = schedule.model_dump()
    pool = active_senders(session, schedule)
    all_rows = session.exec(
        select(OutboxSender)
        .where(OutboxSender.project_id == schedule.project_id)
        .order_by(col(OutboxSender.created_at), col(OutboxSender.connector_id))
    ).all()
    active_states = {
        slot.connector_id: sender_pacing_state(session, schedule, slot, now, sender_count=len(pool))
        for slot in pool
    }

    sender_entries: list[dict[str, Any]] = []
    if all_rows:
        for row in all_rows:
            state = active_states.get(row.connector_id)
            effective_limit = state.effective_limit if state else row.daily_limit
            sender_entries.append(
                {
                    "connector_id": row.connector_id,
                    "label": connector_labels.get(row.connector_id, "Gmail"),
                    "enabled": row.enabled,
                    "daily_limit": row.daily_limit,
                    "effective_daily_limit": effective_limit,
                    "warmup_started_at": row.warmup_started_at,
                    "warming_up": row.warmup_started_at is not None
                    and effective_limit < row.daily_limit,
                    "sent_today": state.attempts_today if state else 0,
                    "next_send_at": state.next_send_at if state and schedule.enabled else None,
                }
            )
    else:
        for slot in pool:
            state = active_states[slot.connector_id]
            sender_entries.append(
                {
                    "connector_id": slot.connector_id,
                    "label": connector_labels.get(slot.connector_id, "Gmail"),
                    "enabled": True,
                    "daily_limit": slot.daily_limit,
                    "effective_daily_limit": state.effective_limit,
                    "warmup_started_at": slot.warmup_started_at,
                    "warming_up": False,
                    "sent_today": state.attempts_today,
                    "next_send_at": state.next_send_at if schedule.enabled else None,
                }
            )

    base["senders"] = sender_entries
    base["effective_daily_limit"] = (
        sum(entry["effective_daily_limit"] for entry in sender_entries if entry["enabled"])
        or schedule.daily_limit
    )
    return base


def _latest_sent_by_thread(
    session: Session, project: Project, thread_id: str
) -> OutboxMessage | None:
    stmt = select(OutboxMessage).where(
        OutboxMessage.project_id == project.id,
        OutboxMessage.status == "sent",
        col(OutboxMessage.provider_thread_id) == thread_id,
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(OutboxMessage.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OutboxMessage.tenant_id) == project.tenant_id)
    return session.exec(
        stmt.order_by(col(OutboxMessage.completed_at).desc(), col(OutboxMessage.id).desc()).limit(1)
    ).first()


def _latest_sent_by_recipient(
    session: Session, project: Project, recipient: str
) -> OutboxMessage | None:
    stmt = select(OutboxMessage).where(
        OutboxMessage.project_id == project.id,
        OutboxMessage.status == "sent",
        func.lower(col(OutboxMessage.recipient)) == recipient.strip().lower(),
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(OutboxMessage.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OutboxMessage.tenant_id) == project.tenant_id)
    return session.exec(
        stmt.order_by(col(OutboxMessage.completed_at).desc(), col(OutboxMessage.id).desc()).limit(1)
    ).first()
