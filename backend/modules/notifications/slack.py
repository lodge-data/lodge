"""Slack delivery of subscription notifications through the project's Slack app.

A notification with ``delivery='slack'`` is sent as a direct message from the
project's Slack connection to the subscriber, found in Slack by their Lodge
email. It goes through the governed Slack writer, so the connection's grants
apply (``slack.Message.create``), every message has a receipt, and a repeated
tick never posts the same notification twice.

Rules:

- Only notifications whose project has an active Slack connection are picked
  up; the rest wait, without blocking newer rows, until one is connected.
- A project with several active Slack connections is ambiguous; the row counts
  a failed attempt rather than picking a workspace.
- A rate limit, provider outage, or incomplete request leaves ``sent_at`` NULL
  for the next tick. Any other refusal (no Slack user with that email, a
  missing permission) stops retrying. ``MAX_SEND_ATTEMPTS`` caps retries.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from backend.core.connectors.providers.slack.writeback import escape_text
from backend.core.connectors.service_state import in_service_clause
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    get_writer,
    write_record,
)
from backend.models.access.users import User
from backend.models.communications.notifications import Notification
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.notifications.access import visible_notification_clause

logger = logging.getLogger(__name__)

# Past this many failed attempts the row is stamped ``sent_at`` so a broken
# destination stops consuming ticks. Calibrated so a transient Slack outage
# (about 15 minutes at the 2-minute cadence) still recovers.
MAX_SEND_ATTEMPTS = 8


@dataclass(frozen=True)
class SlackDeliveryResult:
    succeeded: int
    failed: int


def _format_message(event: Optional[Notification]) -> str:
    """The Slack text for a notification, phrased like the activity feed."""
    if event is None or not event.verb:
        return "An event occurred on a project you're subscribed to."
    verb = event.verb
    # Names and labels are user data: escaped so they cannot mention anyone.
    payload = {
        key: escape_text(value) if isinstance(value, str) else value
        for key, value in (event.payload or {}).items()
    }
    if verb == "project.created":
        return f":file_folder: Project created: *{payload.get('name', 'unnamed')}*"
    if verb == "project.renamed":
        return (
            f":pencil2: Project renamed: "
            f"*{payload.get('old_name', '?')}* → *{payload.get('new_name', '?')}*"
        )
    if verb == "project.deleted":
        return f":wastebasket: Project deleted: *{payload.get('name', 'unnamed')}*"
    if verb == "asset.tag.added":
        label = payload.get("label", "?")
        kind = event.asset_kind or "asset"
        return f":label: Tag *{label}* added to {kind}"
    if verb == "asset.tag.removed":
        label = payload.get("label", "?")
        kind = event.asset_kind or "asset"
        return f":label: Tag *{label}* removed from {kind}"
    if verb.startswith("project.member."):
        return f":bust_in_silhouette: Membership change: `{verb}`"
    if verb.startswith("project.access_request."):
        return f":key: Access request: `{verb}`"
    if verb.startswith("asset.share."):
        return f":handshake: Asset share: `{verb}`"
    if verb.startswith("glossary.term."):
        term = payload.get("term", "?")
        return f":books: Glossary term *{term}*: `{verb}`"
    return f":bell: `{verb}`"


def _retryable(exc: ConnectorWriteError) -> bool:
    status = exc.status_code
    return status is None or status == 429 or status >= 500


def _mark_failure(notif: Notification, *, permanent: bool) -> None:
    notif.send_attempts = MAX_SEND_ATTEMPTS if permanent else notif.send_attempts + 1
    if notif.send_attempts >= MAX_SEND_ATTEMPTS:
        notif.sent_at = datetime.now(timezone.utc)


def _slack_connections(
    session: Session, project_ids: set[uuid.UUID]
) -> dict[uuid.UUID, list[ConnectorConfig]]:
    rows = session.exec(
        select(ConnectorConfig).where(
            col(ConnectorConfig.project_id).in_(project_ids),
            ConnectorConfig.connector_type == "slack",
            in_service_clause(),
        )
    ).all()
    by_project: dict[uuid.UUID, list[ConnectorConfig]] = defaultdict(list)
    for row in rows:
        by_project[row.project_id].append(row)
    return by_project


def _send(
    session_factory: Callable[[], Session],
    connector: ConnectorConfig,
    notif: Notification,
    email: str,
) -> None:
    writer = get_writer("slack")
    record = {"user": email, "text": _format_message(notif)}
    context = WriteContext(
        session_factory=session_factory,
        connector_id=connector.id,
        project_id=connector.project_id,
        tenant_id=connector.tenant_id,
        actor_id=None,
        background=True,
    )
    write_record(
        writer,
        context,
        record_type="Message",
        operation="create",
        record=record,
        key=writer.receipt_key(
            record_type="Message",
            operation="create",
            record=record,
            target_key=str(notif.id),
            request_key=str(notif.id),
        ),
    )


def dispatch_slack(
    session: Session,
    *,
    session_factory: Callable[[], Session] | None = None,
    batch_limit: int = 100,
) -> SlackDeliveryResult:
    """Send pending Slack notifications. Owns the transaction: one commit at the end."""
    if session_factory is None:
        from backend.core.db.session import get_session

        session_factory = get_session
    connected_projects = select(ConnectorConfig.project_id).where(
        ConnectorConfig.connector_type == "slack", in_service_clause()
    )
    pending = (
        Notification.delivery == "slack",
        col(Notification.sent_at).is_(None),
        Notification.send_attempts < MAX_SEND_ATTEMPTS,
        col(Notification.project_id).in_(connected_projects),
    )
    pending_users = session.scalars(select(Notification.user_id).where(*pending).distinct()).all()
    visible = or_(
        False,
        *(
            and_(
                col(Notification.user_id) == uid,
                visible_notification_clause(session, uid, conditions=pending),
            )
            for uid in pending_users
        ),
    )
    notifications = list(
        session.scalars(
            select(Notification)
            .where(*pending, visible)
            .order_by(col(Notification.delivered_at).asc())
            .limit(batch_limit)
        )
    )
    if not notifications:
        session.rollback()
        return SlackDeliveryResult(succeeded=0, failed=0)
    connections = _slack_connections(
        session, {n.project_id for n in notifications if n.project_id is not None}
    )
    emails = {
        user.id: user.email
        for user in session.exec(
            select(User).where(col(User.id).in_({n.user_id for n in notifications}))
        )
    }
    succeeded = failed = 0
    try:
        for notif in notifications:
            candidates = connections.get(notif.project_id, []) if notif.project_id else []
            email = emails.get(notif.user_id)
            if len(candidates) != 1 or not email:
                logger.warning(
                    "Slack notification %s not sent: %s",
                    notif.id,
                    "no email on the recipient"
                    if not email
                    else f"{len(candidates)} active Slack connections in the project",
                )
                _mark_failure(notif, permanent=False)
                failed += 1
                continue
            try:
                _send(session_factory, candidates[0], notif, email)
            except ConnectorWriteError as exc:
                logger.warning("Slack notification %s failed: %s", notif.id, exc)
                _mark_failure(notif, permanent=not _retryable(exc))
                failed += 1
                continue
            notif.sent_at = datetime.now(timezone.utc)
            succeeded += 1
        session.commit()
    except Exception:
        session.rollback()
        raise
    return SlackDeliveryResult(succeeded=succeeded, failed=failed)


__all__ = ["MAX_SEND_ATTEMPTS", "SlackDeliveryResult", "dispatch_slack"]
