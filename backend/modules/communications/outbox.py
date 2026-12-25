"""Claim, pace, distribute, and record project email delivery attempts."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, or_, update
from sqlmodel import Session, col, select

from backend.core.auth.asset_capability import verify_project_capability
from backend.core.connectors.security.accounts import require_credential_release
from backend.core.ops.scheduled_tasks.cancellation import ScheduledTaskCancelled
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.models.access.users import User
from backend.models.communications.outbox import OutboxMessage, OutboxSchedule, OutboxSender
from backend.models.connectors.configs import ConnectorConfig
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.models.projects.projects import Project
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.communications.gmail_sender import resolve_gmail_connector, send_gmail_email
from backend.modules.communications.outbox_pacing import SendWindow, effective_daily_limit

logger = logging.getLogger(__name__)
OUTBOX_TASK_NAME = "outbox_delivery_1m"
STALE_AFTER = timedelta(minutes=5)
#: When a queued message becomes eligible: its chosen send time, else when it was queued.
DUE_AT = col(OutboxMessage.due_at)
_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class SenderSlot:
    """One enabled mailbox in a project's Outbox pool."""

    connector_id: uuid.UUID
    daily_limit: int
    warmup_started_at: datetime | None = None


@dataclass(frozen=True)
class SenderPacingState:
    """Live daily utilization and next send opportunity for one mailbox."""

    sender: SenderSlot
    effective_limit: int
    attempts_today: int
    last_attempt_at: datetime | None
    next_send_at: datetime


def queue_window(schedule: OutboxSchedule, *, daily_limit: int | None = None) -> SendWindow:
    return SendWindow(
        ZoneInfo(schedule.timezone_name),
        schedule.starts_at,
        schedule.ends_at,
        schedule.daily_limit if daily_limit is None else daily_limit,
        frozenset(day for day in range(7) if schedule.weekdays & (1 << day)),
    )


def active_senders(session: Session, schedule: OutboxSchedule) -> list[SenderSlot]:
    """Enabled mailboxes for this project, falling back to legacy single-sender schedule."""
    stmt = select(OutboxSender).where(
        OutboxSender.project_id == schedule.project_id,
        col(OutboxSender.enabled).is_(True),
    )
    if schedule.tenant_id is None:
        stmt = stmt.where(col(OutboxSender.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(OutboxSender.tenant_id) == schedule.tenant_id)
    rows = session.exec(
        stmt.order_by(col(OutboxSender.created_at), col(OutboxSender.connector_id))
    ).all()
    if rows:
        return [
            SenderSlot(
                connector_id=row.connector_id,
                daily_limit=row.daily_limit,
                warmup_started_at=row.warmup_started_at,
            )
            for row in rows
        ]
    if schedule.connector_id is None:
        return []
    return [SenderSlot(connector_id=schedule.connector_id, daily_limit=schedule.daily_limit)]


def require_send_access(session: Session, project_id: uuid.UUID, actor: uuid.UUID) -> None:
    user = session.get(User, actor)
    if user is None or not user.is_active:
        raise HTTPException(403, "The queue operator is unavailable.")
    verify_project_capability(session, project_id, user, "app.write")
    verify_project_capability(session, project_id, user, "operation.run.execute")
    verify_project_irb_active(
        session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    verify_project_export_controls(
        session, project_id, actor, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )


def sending_connector(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    connector_id: uuid.UUID | None = None,
) -> ConnectorConfig:
    connector = resolve_gmail_connector(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        connector_id=connector_id,
        main_only=True,
    )
    require_credential_release(
        session, connector, actor_id=actor_id, action="gmail.send", background=True
    )
    return connector


def _sender_attempt_filter(schedule: OutboxSchedule, connector_id: uuid.UUID):
    """Match attempts sent by ``connector_id`` (plus legacy null rows on primary)."""
    if schedule.connector_id == connector_id:
        return or_(
            col(OutboxMessage.connector_id) == connector_id,
            col(OutboxMessage.connector_id).is_(None),
        )
    return col(OutboxMessage.connector_id) == connector_id


def sender_pacing_state(
    session: Session,
    schedule: OutboxSchedule,
    sender: SenderSlot,
    now: datetime,
    *,
    sender_count: int = 1,
) -> SenderPacingState:
    tz = ZoneInfo(schedule.timezone_name)
    limit = effective_daily_limit(
        sender.daily_limit,
        warmup_started_at=sender.warmup_started_at,
        now=now,
        tz=tz,
    )
    window = queue_window(schedule, daily_limit=limit)
    day = now.astimezone(window.timezone).date()
    start = datetime.combine(day, time.min, window.timezone)
    end = datetime.combine(day + timedelta(days=1), time.min, window.timezone)
    _, window_end = window.bounds(day)
    sender_filter = _sender_attempt_filter(schedule, sender.connector_id)
    attempts = session.exec(
        select(func.count())
        .select_from(OutboxMessage)
        .where(
            OutboxMessage.project_id == schedule.project_id,
            sender_filter,
            col(OutboxMessage.attempted_at) >= start,
            col(OutboxMessage.attempted_at) < end,
        )
    ).one()
    last = session.exec(
        select(col(OutboxMessage.attempted_at))
        .where(
            OutboxMessage.project_id == schedule.project_id,
            sender_filter,
            col(OutboxMessage.attempted_at).is_not(None),
        )
        .order_by(col(OutboxMessage.attempted_at).desc())
        .limit(1)
    ).first()
    pinned_queued = session.exec(
        select(func.count())
        .select_from(OutboxMessage)
        .where(
            OutboxMessage.project_id == schedule.project_id,
            OutboxMessage.status == "queued",
            col(OutboxMessage.connector_id) == sender.connector_id,
            DUE_AT < window_end,
        )
    ).one()
    unpinned_queued = session.exec(
        select(func.count())
        .select_from(OutboxMessage)
        .where(
            OutboxMessage.project_id == schedule.project_id,
            OutboxMessage.status == "queued",
            col(OutboxMessage.connector_id).is_(None),
            DUE_AT < window_end,
        )
    ).one()
    share_unpinned = (
        (unpinned_queued + max(1, sender_count) - 1) // max(1, sender_count)
        if unpinned_queued
        else 0
    )
    queued_for_sender = pinned_queued + share_unpinned
    next_at = window.next_attempt(
        now=now,
        attempts_today=attempts,
        last_attempt_at=last,
        queued_today=queued_for_sender or None,
    )
    return SenderPacingState(
        sender=sender,
        effective_limit=limit,
        attempts_today=attempts,
        last_attempt_at=last,
        next_send_at=next_at,
    )


def next_send_at(session: Session, schedule: OutboxSchedule, now: datetime) -> datetime:
    senders = active_senders(session, schedule)
    if not senders:
        return queue_window(schedule).next_attempt(
            now=now, attempts_today=0, last_attempt_at=None, queued_today=None
        )
    states = [
        sender_pacing_state(session, schedule, sender, now, sender_count=len(senders))
        for sender in senders
    ]
    return min(state.next_send_at for state in states)


def claim(
    session: Session, project_id: uuid.UUID, now: datetime
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID] | None:
    """Reserve one due message on the least-utilized ready sender."""
    schedule = session.exec(
        select(OutboxSchedule)
        .where(OutboxSchedule.project_id == project_id)
        .with_for_update(skip_locked=True)
    ).first()
    if not schedule or not schedule.enabled:
        return None
    senders = active_senders(session, schedule)
    if schedule.enabled_by is None or not senders:
        schedule.enabled = False
        return None

    in_flight_connectors = set(
        session.exec(
            select(col(OutboxMessage.connector_id)).where(
                OutboxMessage.project_id == project_id,
                OutboxMessage.status == "sending",
            )
        ).all()
    )
    # Legacy null connector_id in-flight blocks the primary connector only.
    if None in in_flight_connectors and schedule.connector_id is not None:
        in_flight_connectors.add(schedule.connector_id)

    ready_states: list[SenderPacingState] = []
    for sender in senders:
        if sender.connector_id in in_flight_connectors:
            continue
        state = sender_pacing_state(session, schedule, sender, now, sender_count=len(senders))
        if state.next_send_at <= now:
            ready_states.append(state)

    if not ready_states:
        return None

    # Balance across mailboxes by lowest daily utilization, then fewest sends, then oldest send.
    ready_states.sort(
        key=lambda st: (
            st.attempts_today / max(1, st.effective_limit),
            st.attempts_today,
            st.last_attempt_at or _EPOCH,
            str(st.sender.connector_id),
        )
    )

    for state in ready_states:
        cid = state.sender.connector_id
        # Priority 1: messages pinned to this exact mailbox (replies & follow-ups).
        message = session.exec(
            select(OutboxMessage)
            .where(
                OutboxMessage.project_id == project_id,
                OutboxMessage.status == "queued",
                col(OutboxMessage.connector_id) == cid,
                DUE_AT <= now,
            )
            .order_by(DUE_AT, col(OutboxMessage.id))
            .limit(1)
            .with_for_update()
        ).first()
        # Priority 2: unpinned cold messages distributed across the pool.
        if message is None:
            message = session.exec(
                select(OutboxMessage)
                .where(
                    OutboxMessage.project_id == project_id,
                    OutboxMessage.status == "queued",
                    col(OutboxMessage.connector_id).is_(None),
                    DUE_AT <= now,
                )
                .order_by(DUE_AT, col(OutboxMessage.id))
                .limit(1)
                .with_for_update()
            ).first()
        if message is not None:
            message.status = "sending"
            message.connector_id = cid
            message.attempted_at = now
            return message.id, cid, schedule.enabled_by
    return None


def _deliver(
    session: Session,
    project_id: uuid.UUID,
    message_id: uuid.UUID,
    connector_id: uuid.UUID,
    sender_actor: uuid.UUID,
    *,
    now: datetime | None = None,
) -> None:
    message = session.exec(
        select(OutboxMessage)
        .where(OutboxMessage.id == message_id, OutboxMessage.project_id == project_id)
        .with_for_update()
    ).first()
    schedule = session.get(OutboxSchedule, project_id)
    project = session.get(Project, project_id)
    if message is None or message.status != "sending":
        return
    enabled_ids = {s.connector_id for s in active_senders(session, schedule)} if schedule else set()
    if (
        project is None
        or schedule is None
        or not schedule.enabled
        or connector_id not in enabled_ids
        or schedule.enabled_by != sender_actor
        or message.tenant_id != project.tenant_id
        or schedule.tenant_id != project.tenant_id
        or message.queued_by is None
        or (message.connector_id is not None and message.connector_id != connector_id)
    ):
        message.status = "blocked"
        message.error = "Sending is paused or the sender changed."
    else:
        now = now or datetime.now(timezone.utc)
        window = queue_window(schedule)
        day = now.astimezone(window.timezone).date()
        start, end = window.bounds(day)
        if (
            day.weekday() not in window.weekdays
            or not start <= now < end
            or message.attempted_at is None
            or message.attempted_at.astimezone(window.timezone).date() != day
        ):
            message.status = "queued"
            message.attempted_at = None
            return
        try:
            require_send_access(session, project_id, sender_actor)
            require_send_access(session, project_id, message.queued_by)
            sending_connector(session, project_id, project.tenant_id, sender_actor, connector_id)
        except (HTTPException, EmailDeliveryError):
            message.status = "blocked"
            message.error = "The sending account or project permission is unavailable."
        else:
            rfc_message_id = message.rfc_message_id or f"<{message.id}@outbox.lodge>"
            try:
                result = send_gmail_email(
                    session,
                    project_id=project_id,
                    tenant_id=project.tenant_id,
                    connector_id=connector_id,
                    actor_id=sender_actor,
                    background=True,
                    to=[message.recipient],
                    subject=message.subject,
                    text=message.body,
                    thread_id=message.provider_thread_id,
                    in_reply_to=message.in_reply_to,
                    references=message.in_reply_to,
                    message_id=rfc_message_id,
                )
            except EmailDeliveryError:
                message.status = "unconfirmed"
                message.error = (
                    "Delivery could not be confirmed. Check the mailbox before resending."
                )
            else:
                provider_id = result.get("provider_message_id")
                if isinstance(provider_id, str) and provider_id:
                    message.status = "sent"
                    message.connector_id = connector_id
                    message.provider_message_id = provider_id
                    thread_id = result.get("provider_thread_id")
                    if isinstance(thread_id, str) and thread_id and not message.provider_thread_id:
                        message.provider_thread_id = thread_id
                    message.rfc_message_id = rfc_message_id
                else:
                    message.status = "unconfirmed"
                    message.error = "The mailbox did not return a delivery receipt."
    message.completed_at = datetime.now(timezone.utc)


def _report_sweep_progress(session: Session, completed: int, total: int) -> None:
    state = session.get(ScheduledTaskState, OUTBOX_TASK_NAME, populate_existing=True)
    if state is None:
        return
    if state.cancel_requested_at is not None:
        raise ScheduledTaskCancelled("Outbox delivery sweep cancelled.")
    state.progress_phase = "delivery"
    state.progress_message = f"Checked {completed} of {total} project outboxes."
    state.progress_current = completed
    state.progress_total = total
    state.progress_updated_at = datetime.now(timezone.utc)
    session.commit()


def run_scheduled_outbox(session: Session) -> None:
    now = datetime.now(timezone.utc)
    session.execute(
        update(OutboxMessage)
        .where(
            col(OutboxMessage.status) == "sending",
            col(OutboxMessage.attempted_at) <= now - STALE_AFTER,
        )
        .values(
            status="unconfirmed",
            error="Delivery was interrupted. Check the mailbox before resending.",
            completed_at=now,
        )
    )
    projects = session.exec(
        select(OutboxSchedule.project_id).where(
            col(OutboxSchedule.enabled).is_(True),
            select(col(OutboxMessage.id))
            .where(
                OutboxMessage.project_id == OutboxSchedule.project_id,
                OutboxMessage.status == "queued",
                DUE_AT <= now,
            )
            .exists(),
        )
    ).all()
    session.commit()
    _report_sweep_progress(session, 0, len(projects))
    for completed, project_id in enumerate(projects, 1):
        try:
            schedule = session.get(OutboxSchedule, project_id)
            max_claims = max(1, len(active_senders(session, schedule))) if schedule else 1
            for _ in range(max_claims):
                reservation = claim(session, project_id, datetime.now(timezone.utc))
                session.commit()
                if not reservation:
                    break
                _deliver(session, project_id, *reservation)
                session.commit()
        except Exception:
            session.rollback()
            logger.exception("Outbox worker could not process project %s", project_id)
        _report_sweep_progress(session, completed, len(projects))
