"""Project CRM outbox commands. Connector credentials stay in the worker."""

from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta, timezone
from typing import Annotated, Literal
from zoneinfo import ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy import func, tuple_, update
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.clients.fixed_window import count_in_window
from backend.core.connectors.service_state import in_service_clause
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.access.users import User
from backend.models.communications.outbox import OutboxMessage, OutboxSchedule
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.modules.communications.email_sender import (
    EmailDeliveryError,
    normalize_recipients,
    validate_message_fields,
)
from backend.modules.communications.gmail_sender import resolve_gmail_connector, send_gmail_email
from backend.modules.communications.outbox import (
    DUE_AT,
    next_send_at,
    queue_window,
    sending_connector,
)
from backend.modules.communications.outbox_pool import (
    SenderSpec,
    resolve_reply_context,
    serialize_schedule_with_senders,
    sync_schedule_senders,
)

router = APIRouter()

#: How far ahead a message may be scheduled.
SEND_AFTER_HORIZON = timedelta(days=365)
#: Test emails one person may send in one project per hour.
TEST_SENDS_PER_HOUR = 20
TEST_SUBJECT_PREFIX = "[Test] "
TEST_FIELDS_INVALID = (
    "Your Lodge account needs a valid email address, and the test needs a subject and message."
)


class QueueMessage(BaseModel):
    command: Literal["queue"]
    id: uuid.UUID
    recipient: Annotated[str, StringConstraints(min_length=1, max_length=320)]
    subject: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    body: Annotated[str, StringConstraints(min_length=1, max_length=100_000)]
    #: The earliest time to send; omitted or past sends at the next open slot.
    send_after: AwareDatetime | None = None
    #: Optional pinned mailbox; omit on cold outreach to distribute across the pool.
    connector_id: uuid.UUID | None = None
    #: Optional prior sent OutboxMessage ID to reply/follow up in-thread from the same mailbox.
    reply_to_message_id: uuid.UUID | None = None
    #: Optional Gmail threadId to reply inside.
    provider_thread_id: Annotated[str, StringConstraints(min_length=1, max_length=256)] | None = (
        None
    )
    #: Optional RFC Message-ID for In-Reply-To / References headers.
    in_reply_to: Annotated[str, StringConstraints(min_length=1, max_length=512)] | None = None
    #: When true, automatically pin the latest sent mailbox & thread for this recipient.
    follow_up: bool = False


class ScheduleSender(BaseModel):
    connector_id: uuid.UUID
    daily_limit: int = Field(ge=1, le=500)
    enabled: bool = True
    warmup_enabled: bool = False


class SetSchedule(BaseModel):
    command: Literal["schedule"]
    enabled: bool
    timezone_name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    starts_at: time
    ends_at: time
    daily_limit: int = Field(ge=1, le=500)
    weekdays: int = Field(ge=1, le=127)
    connector_id: uuid.UUID | None = None
    senders: list[ScheduleSender] | None = None


class PauseSchedule(BaseModel):
    command: Literal["pause"]


class CancelMessage(BaseModel):
    command: Literal["cancel"]
    id: uuid.UUID


class RescheduleMessage(BaseModel):
    command: Literal["reschedule"]
    id: uuid.UUID
    #: The new earliest send time; ``None`` sends at the next open slot.
    send_after: AwareDatetime | None = None


class SendTestMessage(BaseModel):
    """Send this subject and message to the signed-in person's own address now.

    A test never joins the queue, never counts toward the daily limit, and
    cannot be addressed to anyone else.
    """

    command: Literal["send_test"]
    subject: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    body: Annotated[str, StringConstraints(min_length=1, max_length=100_000)]
    connector_id: uuid.UUID | None = None


def _send_after(value: datetime | None, now: datetime) -> datetime | None:
    """A future send time within the horizon, or ``None`` for the next open slot."""
    if value is None or value <= now:
        return None
    if value > now + SEND_AFTER_HORIZON:
        raise HTTPException(422, "Schedule the email within the next year.")
    return value


def _require_main() -> None:
    if current_project_branch_id() is not None:
        raise HTTPException(409, "Open Main to use the email Outbox.")


def _next_send_at(session: Session, schedule: OutboxSchedule | None) -> datetime | None:
    """When the next queued message will go out, or ``None`` when nothing will."""
    if schedule is None or not schedule.enabled:
        return None
    earliest_due = session.exec(
        select(func.min(DUE_AT)).where(
            OutboxMessage.project_id == schedule.project_id, OutboxMessage.status == "queued"
        )
    ).one()
    if earliest_due is None:
        return None
    return next_send_at(session, schedule, max(datetime.now(timezone.utc), earliest_due))


def _view(session: Session, project: Project, before: str | None = None) -> dict:
    schedule = session.get(OutboxSchedule, project.id)
    statement = select(OutboxMessage).where(
        OutboxMessage.project_id == project.id, OutboxMessage.tenant_id == project.tenant_id
    )
    if before is not None:
        try:
            timestamp, cursor_id = before.rsplit("|", 1)
            cursor_time = datetime.fromisoformat(timestamp)
            if cursor_time.tzinfo is None:
                raise ValueError
            cursor = (cursor_time, uuid.UUID(cursor_id))
        except ValueError:
            raise HTTPException(422, "Invalid Outbox page cursor.") from None
        statement = statement.where(
            tuple_(col(OutboxMessage.queued_at), col(OutboxMessage.id)) < cursor
        )
    rows = session.exec(
        statement.order_by(col(OutboxMessage.queued_at).desc(), col(OutboxMessage.id).desc()).limit(
            101
        )
    ).all()
    connectors = session.exec(
        select(
            ConnectorConfig.id,
            ConnectorConfig.display_name,
            ConnectorAccount.provider_login,
        )
        .outerjoin(ConnectorAccount, col(ConnectorConfig.account_id) == col(ConnectorAccount.id))
        .where(
            ConnectorConfig.project_id == project.id,
            ConnectorConfig.connector_type == "gmail",
            main_owned_clause(ConnectorConfig),
            in_service_clause(),
            ConnectorConfig.tenant_id == project.tenant_id,
        )
    ).all()
    connector_labels = {id_: (login or display or "Gmail") for id_, display, login in connectors}
    now = datetime.now(timezone.utc)
    return {
        # The project this queue belongs to, so an app can link to its
        # project-scoped pages, such as connecting Gmail there.
        "project_id": project.id,
        "schedule": serialize_schedule_with_senders(
            session, schedule, now=now, connector_labels=connector_labels
        ),
        "next_send_at": _next_send_at(session, schedule),
        "messages": [row.model_dump() for row in rows[:100]],
        "next_before": f"{rows[99].queued_at.isoformat()}|{rows[99].id}"
        if len(rows) > 100
        else None,
        "senders": [
            {"id": id_, "label": display, "email": login} for id_, display, login in connectors
        ],
    }


@router.get("/outbox")
def read_outbox(
    project_id: uuid.UUID,
    before: str | None = None,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    _require_main()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "app.read")
        verify_project_capability(session, project_id, user, "operation.run.execute")
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(404, "Project not found.")
        return _view(session, project, before)


def _require_schedule_admin(session: Session, project_id: uuid.UUID, user: AuthUser) -> None:
    verify_project_capability(session, project_id, user, "project.member.manage")


def _set_schedule(session: Session, project: Project, actor: uuid.UUID, body: SetSchedule) -> None:
    schedule = session.get(OutboxSchedule, project.id)
    if schedule is None:
        schedule = OutboxSchedule(project_id=project.id, tenant_id=project.tenant_id)
    for key in ("timezone_name", "starts_at", "ends_at", "daily_limit", "weekdays"):
        setattr(schedule, key, getattr(body, key))
    try:
        queue_window(schedule)
    except (ValueError, ZoneInfoNotFoundError):
        raise HTTPException(
            422, "Choose a valid time zone and a same-day sending window."
        ) from None
    sender_specs = (
        [
            SenderSpec(
                connector_id=item.connector_id,
                daily_limit=item.daily_limit,
                enabled=item.enabled,
                warmup_enabled=item.warmup_enabled,
            )
            for item in body.senders
        ]
        if body.senders is not None
        else None
    )
    sync_schedule_senders(
        session,
        project=project,
        schedule=schedule,
        actor=actor,
        senders_input=sender_specs,
        legacy_connector_id=body.connector_id,
        enabled=body.enabled,
        now=datetime.now(timezone.utc),
        verify_connector=sending_connector,
    )
    schedule.enabled = body.enabled
    session.add(schedule)


def _queue(session: Session, project: Project, actor: uuid.UUID, body: QueueMessage) -> None:
    try:
        recipients = normalize_recipients([body.recipient])
        subject, text, _, _ = validate_message_fields(
            subject=body.subject, text=body.body, html=None, reply_to=None
        )
    except EmailDeliveryError:
        raise HTTPException(422, "Enter one valid recipient, a subject, and a message.") from None
    if len(recipients) != 1 or not text:
        raise HTTPException(422, "Enter one valid recipient, a subject, and a message.")
    now = datetime.now(timezone.utc)
    send_after = _send_after(body.send_after, now)
    prior = session.get(OutboxMessage, (body.id, project.id))
    if prior is not None:
        # A repeated request (same id, sender and message) is a no-op; the
        # send time is left as stored, since "reschedule" is how it changes.
        if prior.queued_by == actor and (prior.recipient, prior.subject, prior.body) == (
            recipients[0],
            subject,
            text,
        ):
            return
        raise HTTPException(409, "This queue request has already been used.")
    connector_id, thread_id, in_reply_to = resolve_reply_context(
        session,
        project=project,
        recipient=recipients[0],
        connector_id=body.connector_id,
        reply_to_message_id=body.reply_to_message_id,
        provider_thread_id=body.provider_thread_id,
        in_reply_to=body.in_reply_to,
        follow_up=body.follow_up,
    )
    session.add(
        OutboxMessage(
            id=body.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            queued_by=actor,
            connector_id=connector_id,
            recipient=recipients[0],
            subject=subject,
            body=text,
            queued_at=now,
            send_after=send_after,
            provider_thread_id=thread_id,
            in_reply_to=in_reply_to,
        )
    )


def _test_connector_id(
    session: Session, project: Project, requested: uuid.UUID | None
) -> uuid.UUID | None:
    """The chosen account, else the one the schedule sends from, else the only one."""
    if requested is not None:
        return requested
    schedule = session.get(OutboxSchedule, project.id)
    return schedule.connector_id if schedule is not None else None


def _send_test(session: Session, project: Project, actor: uuid.UUID, body: SendTestMessage) -> str:
    """Send one test to the actor's own address through the project's Gmail now."""
    person = session.get(User, actor)
    try:
        recipients = normalize_recipients([person.email if person else ""])
        subject, text, _, _ = validate_message_fields(
            subject=f"{TEST_SUBJECT_PREFIX}{body.subject}"[:500],
            text=body.body,
            html=None,
            reply_to=None,
        )
    except EmailDeliveryError:
        recipients, text = [], ""
    if len(recipients) != 1 or not text:
        raise HTTPException(422, TEST_FIELDS_INVALID)
    try:
        connector = resolve_gmail_connector(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            connector_id=_test_connector_id(session, project, body.connector_id),
            main_only=True,
        )
    except EmailDeliveryError:
        raise HTTPException(
            409,
            "Connect a Gmail account to this project, or choose one in Sending settings, "
            "then send the test again.",
        ) from None
    try:
        (count,) = count_in_window(
            "outbox-test", [f"{project.id}:{actor}"], window_seconds=3600
        ).counts
    except Exception as exc:
        raise HTTPException(
            503, "Test emails are unavailable right now. Try again shortly."
        ) from exc
    if count > TEST_SENDS_PER_HOUR:
        raise HTTPException(
            429,
            f"You have sent {TEST_SENDS_PER_HOUR} test emails this hour. Try again later.",
            headers={"Retry-After": "3600"},
        )
    try:
        result = send_gmail_email(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            connector_id=connector.id,
            actor_id=actor,
            background=False,
            to=recipients,
            subject=subject,
            text=text,
        )
    except EmailDeliveryError as exc:
        session.commit()
        raise HTTPException(409, f"Gmail did not send the test: {exc}") from None
    # Keeps any token the send refreshed or marked rejected.
    session.commit()
    if not result.get("provider_message_id"):
        raise HTTPException(
            502, "Gmail did not confirm the test. Check your inbox before sending another."
        )
    return recipients[0]


def _update_queued(
    session: Session, project_id: uuid.UUID, message_id: uuid.UUID, **values: object
) -> None:
    """Change a message that is still queued; 409 once the worker or a person moved it on."""
    changed = session.execute(
        update(OutboxMessage)
        .where(
            col(OutboxMessage.project_id) == project_id,
            col(OutboxMessage.id) == message_id,
            col(OutboxMessage.status) == "queued",
        )
        .values(**values)
        .returning(col(OutboxMessage.id))
    ).scalar_one_or_none()
    if changed is None:
        raise HTTPException(409, "This message is no longer queued.")


@router.post("/outbox")
def update_outbox(
    project_id: uuid.UUID,
    body: Annotated[
        QueueMessage
        | SetSchedule
        | PauseSchedule
        | CancelMessage
        | RescheduleMessage
        | SendTestMessage,
        Field(discriminator="command"),
    ],
    user: AuthUser = Depends(get_current_user),
) -> dict:
    _require_main()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "app.write")
        verify_project_capability(session, project_id, user, "operation.run.execute")
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        if (
            user.principal_kind != "user"
            or user.granted_scopes is not None
            or user.view_as_user_id is not None
            or user.view_as_role_id is not None
            or user.view_as_group_ids
        ):
            raise HTTPException(403, "Use your signed-in Lodge account to manage the Outbox.")
        actor = parse_actor(user)
        if isinstance(body, SendTestMessage):
            project = session.get(Project, project_id)
            if project is None:
                raise HTTPException(404, "Project not found.")
            sent_to = _send_test(session, project, actor, body)
            return {**_view(session, project), "test_sent_to": sent_to}
        project = session.exec(
            select(Project).where(Project.id == project_id).with_for_update()
        ).first()
        if project is None:
            raise HTTPException(404, "Project not found.")
        if isinstance(body, (SetSchedule, PauseSchedule)):
            _require_schedule_admin(session, project_id, user)
            locked_schedule = session.exec(
                select(OutboxSchedule)
                .where(OutboxSchedule.project_id == project_id)
                .with_for_update()
            ).first()
            if isinstance(body, SetSchedule):
                _set_schedule(session, project, actor, body)
            elif locked_schedule is not None:
                locked_schedule.enabled = False
        elif isinstance(body, QueueMessage):
            _queue(session, project, actor, body)
        elif isinstance(body, RescheduleMessage):
            send_after = _send_after(body.send_after, datetime.now(timezone.utc))
            _update_queued(session, project_id, body.id, send_after=send_after)
        else:
            _update_queued(
                session,
                project_id,
                body.id,
                status="cancelled",
                completed_at=datetime.now(timezone.utc),
            )
        session.commit()
        return _view(session, project)
