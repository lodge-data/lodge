"""Email digest delivery — daily/weekly batched notifications.

Unlike the per-event Slack worker, email digests batch:
one email per user per cadence window containing every unsent
``delivery=email`` notification.

Pattern:

- Scheduled task ticks hourly (``email_digest_1h``). Each tick
  iterates users with ``email_digest_prefs.cadence != 'off'`` whose
  interval has elapsed since ``last_sent_at`` (or NULL = never
  sent, always due).
- For each due user, load their unsent email notifications, group
  them into a single digest, hand off to the ``EmailSender``, then
  stamp ``sent_at`` on each notification + ``last_sent_at`` on
  the pref row.
- Zero-notif users get ``last_sent_at`` stamped anyway (prevents
  tight-looping on empty inboxes) but no email is sent.
- The SMTP side is hidden behind the ``EmailSender`` Protocol —
  mirrors the ``HttpPoster`` pattern from the Slack worker. Tests inject a
  FakeSender; production injects the smtplib-backed default.

If no SMTP is configured (``settings.smtp_host`` empty), the
default sender is a log-only no-op. That keeps the scheduled task
harmless in dev without requiring real mail infra.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional, Protocol

from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.communications.email_digest_prefs import EmailDigestPref
from backend.models.communications.notifications import Notification
from backend.modules.communications.email_i18n import email_copy
from backend.modules.notifications.access import visible_notification_clause
from backend.modules.tenants.locales import get_effective_user_locale

logger = logging.getLogger(__name__)

# Interval between digests per cadence. A user's next digest is due
# when now - last_sent_at >= interval for their cadence. Values
# sized to match user expectations rather than cron-snap — if a
# user picks "daily" they expect roughly-daily, not "exactly 86400
# seconds after the last one".
_INTERVALS: dict[str, timedelta] = {
    "daily": timedelta(hours=23),  # a little short of 24h so a daily run lands same time each day
    "weekly": timedelta(days=6, hours=23),
}


@dataclass
class DigestMessage:
    """Composed digest for one user. ``subject`` + ``body`` go to
    the EmailSender as-is; the sender doesn't compose anything."""

    to_email: str
    subject: str
    body: str


@dataclass(frozen=True)
class EmailDigestResult:
    sent: int  # users who received a digest this tick
    skipped_empty: int  # users whose cadence was due but had no unsent items
    skipped_not_due: int  # users whose cadence wasn't due yet
    failed: int


class EmailSender(Protocol):
    """Minimal protocol for the mail-send call. Mirrors HttpPoster
    from the Slack worker — tests inject a FakeSender without pulling
    smtplib into the test surface."""

    def __call__(self, message: DigestMessage) -> None:  # pragma: no cover
        """Send the message. Must raise on failure — the dispatcher
        catches + records the exception."""
        ...


def _one_line(value: object) -> str:
    """User-supplied text on one line, so it cannot add lines to the digest."""
    return " ".join(str(value).split()) if value else ""


def _format_row(event: Optional[Notification], locale: str = "en") -> str:
    """One-line summary of a single event for the digest body. Kept
    trivially simple — the digest is plain text, not HTML, and a
    full block-kit-style rendering lives in the web inbox."""
    copy = email_copy(locale)
    if event is None or not event.verb:
        return copy.fallback_event
    verb = event.verb
    payload = event.payload or {}
    if verb == "project.created":
        return copy.project_created.format(name=payload.get("name", "unnamed"))
    if verb == "project.renamed":
        return copy.project_renamed.format(
            old_name=payload.get("old_name", "?"),
            new_name=payload.get("new_name", "?"),
        )
    if verb == "project.deleted":
        return copy.project_deleted.format(name=payload.get("name", "unnamed"))
    if verb == "asset.tag.added":
        label = payload.get("label", "?")
        kind = event.asset_kind or "asset"
        return copy.tag_added.format(label=label, kind=kind)
    if verb == "asset.tag.removed":
        label = payload.get("label", "?")
        kind = event.asset_kind or "asset"
        return copy.tag_removed.format(label=label, kind=kind)
    if verb.startswith("project.member."):
        return copy.membership_change.format(verb=verb)
    if verb.startswith("project.access_request."):
        return copy.access_request.format(verb=verb)
    if verb.startswith("asset.share."):
        return copy.asset_share.format(verb=verb)
    if verb == "tenant.signup.credits_failed":
        return f"Signup {payload['signup_id']} needs AI credits. Check the signup grant error."
    if verb == "tenant.signup.checkout_failed":
        return (
            f"Signup {payload['signup_id']} chose {payload.get('plan', 'a paid plan')} but "
            "Stripe Checkout could not open. Check the Stripe settings."
        )
    if verb == "tenant.usage.threshold":
        return copy.usage_threshold.format(
            tenant=payload.get("tenant_name", "?"),
            metric=payload.get("metric", "?"),
            threshold=payload.get("threshold", "?"),
        )
    if verb == "tenant.invoice.drafted":
        return copy.invoice_drafted.format(
            tenant=payload.get("tenant_name", "?"), period=payload.get("period", "?")
        )
    if verb == "tenant.billing.state":
        template = {
            "past_due": copy.billing_past_due,
            "restricted": copy.billing_restricted,
            "active": copy.billing_restored,
            "canceled": copy.billing_canceled,
        }.get(str(payload.get("state")))
        if template is not None:
            return template.format(tenant=payload.get("tenant_name", "?"))
    if verb == "tenant.billing.trial_ending":
        return copy.billing_trial_ending.format(
            tenant=payload.get("tenant_name", "?"),
            date=payload.get("trial_ends_on", "?"),
            plan=payload.get("plan_name", "?"),
        )
    if verb == "connector.login.requested":
        sources = payload.get("sources") or []
        names = [_one_line(item.get("name")) for item in sources if isinstance(item, dict)]
        return copy.login_requested.format(
            asker=_one_line(payload.get("requested_by_name")) or "?",
            sources=", ".join(name for name in names if name) or "?",
        )
    if verb.startswith("glossary.term."):
        term = payload.get("term", "?")
        return copy.glossary_term.format(term=term, verb=verb)
    return verb


def _compose_digest(
    user: User,
    notifications: list[Notification],
    locale: str = "en",
) -> DigestMessage:
    """Build the digest message from a batch of notifications.
    Pure — no I/O, easy to unit-test independently."""
    copy = email_copy(locale)
    lines = [copy.digest_heading, ""]
    for n in notifications:
        lines.append(f"  - {_format_row(n, locale)}")
    lines.append("")
    lines.append(copy.digest_preferences)
    count = len(notifications)
    return DigestMessage(
        to_email=user.email,
        subject=(
            copy.digest_subject_one if count == 1 else copy.digest_subject_many.format(count=count)
        ),
        body="\n".join(lines),
    )


def _cadence_is_due(cadence: str, last_sent_at: Optional[datetime], now: datetime) -> bool:
    """A digest is due when the cadence interval has elapsed since
    last_sent_at, or when last_sent_at is NULL (first digest).

    Normalizes ``last_sent_at`` to TZ-aware UTC if the DB returned
    naive (the column is ``DateTime(timezone=True)`` so Postgres
    returns aware, but SQLite and some driver paths can strip the
    tzinfo on the way back). Treating a naive value as UTC matches
    how every other timestamp in the codebase is written (UTC via
    ``utcnow()``)."""
    if cadence == "off":
        return False
    if cadence not in _INTERVALS:
        return False
    if last_sent_at is None:
        return True
    if last_sent_at.tzinfo is None:
        last_sent_at = last_sent_at.replace(tzinfo=timezone.utc)
    return now - last_sent_at >= _INTERVALS[cadence]


def _pending_notifications_for_user(
    session: Session, user_id: uuid.UUID, limit: int
) -> list[Notification]:
    stmt = (
        select(Notification)
        .where(
            Notification.user_id == user_id,
            Notification.delivery == "email",
            visible_notification_clause(session, user_id),
            col(Notification.sent_at).is_(None),
        )
        .order_by(col(Notification.delivered_at).asc())
        .limit(limit)
    )
    return list(session.scalars(stmt))


def dispatch_email_digests(
    session: Session,
    *,
    sender: EmailSender,
    now: Optional[datetime] = None,
    per_user_limit: int = 200,
) -> EmailDigestResult:
    """Send digest emails for every user whose cadence is due.

    **Commit semantics**: owns the transaction. One COMMIT at the
    end on success; rollback + re-raise on any unhandled
    exception. Per-user sender failures are caught + recorded on
    the pref row's ``last_error`` so one broken mailbox doesn't
    kill the whole batch.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    prefs = list(session.scalars(select(EmailDigestPref).where(EmailDigestPref.cadence != "off")))
    if not prefs:
        session.rollback()
        return EmailDigestResult(sent=0, skipped_empty=0, skipped_not_due=0, failed=0)
    due = [p for p in prefs if _cadence_is_due(p.cadence, p.last_sent_at, now)]
    skipped_not_due = len(prefs) - len(due)
    if not due:
        session.rollback()
        return EmailDigestResult(
            sent=0,
            skipped_empty=0,
            skipped_not_due=skipped_not_due,
            failed=0,
        )

    # Batch-load users for the due set (one IN-query).
    user_ids = [p.user_id for p in due]
    users = {u.id: u for u in session.scalars(select(User).where(col(User.id).in_(user_ids)))}

    sent = 0
    skipped_empty = 0
    failed = 0
    try:
        for pref in due:
            user = users.get(pref.user_id)
            if user is None:
                # User was deleted since the pref row was created.
                # CASCADE should have swept the pref too, but race.
                # Skip this tick + let the next one rediscover.
                continue
            notifications = _pending_notifications_for_user(session, pref.user_id, per_user_limit)
            if not notifications:
                # Cadence is due but nothing to send. Stamp
                # last_sent_at so we don't tight-loop on empty
                # inboxes every tick.
                pref.last_sent_at = now
                pref.last_error = None
                session.add(pref)
                skipped_empty += 1
                continue
            digest = _compose_digest(
                user,
                notifications,
                get_effective_user_locale(session, user=user),
            )
            if pref.test_mode:
                # Short-circuit — operators validating the digest
                # compose without committing to real email sends.
                logger.info(
                    "email digest test_mode user=%s count=%d",
                    user.id,
                    len(notifications),
                )
            else:
                try:
                    sender(digest)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "email digest send failed user=%s: %s",
                        user.id,
                        exc,
                    )
                    pref.last_error = str(exc)[:500]
                    session.add(pref)
                    failed += 1
                    continue
            # Stamp sent_at on each notification in the digest.
            for n in notifications:
                n.sent_at = now
                session.add(n)
            pref.last_sent_at = now
            pref.last_error = None
            session.add(pref)
            sent += 1
        session.commit()
    except Exception:
        session.rollback()
        raise
    return EmailDigestResult(
        sent=sent,
        skipped_empty=skipped_empty,
        skipped_not_due=skipped_not_due,
        failed=failed,
    )


def default_sender() -> EmailSender:
    """Production sender — smtplib if configured, log-only no-op
    otherwise. Lets the scheduled task run in dev without real SMTP.

    Lazy imports + settings check so tests with a FakeSender never
    touch smtplib / the settings surface for mail.
    """
    from backend.config import settings

    host = (settings.smtp_host or "").strip() if hasattr(settings, "smtp_host") else ""
    if not host:

        def _noop(message: DigestMessage) -> None:
            logger.info(
                "email digest (no SMTP configured) to=%s subject=%s",
                message.to_email,
                message.subject,
            )

        return _noop

    def _smtp_send(message: DigestMessage) -> None:
        import smtplib
        from email.message import EmailMessage

        # Strip CR/LF from header values to defend against header
        # injection — EmailMessage doesn't sanitize, so a \r\n in
        # to_email or subject could inject Bcc / forge From. Bodies
        # are set via set_content which is header-safe already.
        safe_to = message.to_email.replace("\r", "").replace("\n", "")
        safe_subject = message.subject.replace("\r", "").replace("\n", "")
        msg = EmailMessage()
        msg["Subject"] = safe_subject
        msg["From"] = settings.smtp_from or settings.smtp_host
        msg["To"] = safe_to
        msg.set_content(message.body)
        with smtplib.SMTP(
            settings.smtp_host,
            settings.smtp_port or 587,
            timeout=10,
        ) as smtp:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_user and settings.smtp_password:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)

    return _smtp_send


def upsert_digest_pref(
    session: Session,
    *,
    user_id: uuid.UUID,
    cadence: str,
    test_mode: bool = False,
    tenant_id: Optional[uuid.UUID] = None,
) -> EmailDigestPref:
    """Create or update a user's digest pref. Idempotent on user_id."""
    from backend.models.communications.email_digest_prefs import DIGEST_CADENCES

    if cadence not in DIGEST_CADENCES:
        raise ValueError(f"Unknown cadence {cadence!r}. Valid: {', '.join(DIGEST_CADENCES)}")
    existing = session.scalars(
        select(EmailDigestPref).where(EmailDigestPref.user_id == user_id)
    ).first()
    if existing is not None:
        existing.cadence = cadence
        existing.test_mode = test_mode
        existing.last_error = None
        session.add(existing)
        session.flush()
        return existing
    row = EmailDigestPref(
        user_id=user_id,
        cadence=cadence,
        test_mode=test_mode,
        tenant_id=tenant_id,
    )
    session.add(row)
    session.flush()
    return row


def get_digest_pref(session: Session, user_id: uuid.UUID) -> Optional[EmailDigestPref]:
    return session.scalars(
        select(EmailDigestPref).where(EmailDigestPref.user_id == user_id)
    ).first()


__all__ = [
    "DigestMessage",
    "EmailDigestResult",
    "EmailSender",
    "_cadence_is_due",
    "_compose_digest",
    "_format_row",
    "default_sender",
    "dispatch_email_digests",
    "get_digest_pref",
    "upsert_digest_pref",
]
