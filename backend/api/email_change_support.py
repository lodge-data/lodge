"""What the self-service and administrator email change routes share.

Both start a change the same way: count it against the limits, record the
request, email the new address, audit it, all in the caller's transaction.
The change itself lives in ``backend.core.auth.email_change``.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import HTTPException, Request, status
from sqlmodel import Session

from backend.api.client_address import client_address
from backend.core.auth.base import AuthUser
from backend.core.auth.email_change import EmailChangeError, StartedChange, start_email_change
from backend.core.clients.fixed_window import count_in_window
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User
from backend.modules.communications.email_change_email import (
    EmailChangeDeliveryUnavailable,
    send_email_change_link,
)
from backend.modules.communications.email_sender import EmailDeliveryError

logger = logging.getLogger(__name__)

#: Changes one account may start per day, and requests one address may send per hour.
_PER_ACCOUNT_PER_DAY = 10
_PER_IP_PER_HOUR = 30
_STATUS_FOR_CODE = {
    "invalid_email": status.HTTP_400_BAD_REQUEST,
    "same_email": status.HTTP_400_BAD_REQUEST,
    "not_changeable": status.HTTP_409_CONFLICT,
    "invalid": status.HTTP_404_NOT_FOUND,
    "used": status.HTTP_409_CONFLICT,
    "withdrawn": status.HTTP_409_CONFLICT,
    "taken": status.HTTP_409_CONFLICT,
    "expired": status.HTTP_410_GONE,
}


def email_change_http_error(exc: EmailChangeError) -> HTTPException:
    return HTTPException(
        status_code=_STATUS_FOR_CODE.get(exc.code, status.HTTP_400_BAD_REQUEST),
        detail={"code": exc.code, "message": exc.message},
    )


def check_rate(namespace: str, limits: tuple[tuple[str, int, int], ...]) -> None:
    """Count one attempt in each ``(identifier, window_seconds, limit)``; fail closed."""
    for identifier, window_seconds, limit in limits:
        try:
            result = count_in_window(namespace, [identifier], window_seconds=window_seconds)
        except Exception as exc:
            logger.exception("The email change limit could not be checked")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Email changes are temporarily unavailable. Try again shortly.",
            ) from exc
        if result.counts[0] > limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many email change requests. Try again later.",
                headers={"Retry-After": str(result.resets_in)},
            )


def _deliver(session: Session, *, account: User, started: StartedChange) -> None:
    """Email the new address. A failed send rolls the transaction back and raises."""
    try:
        send_email_change_link(
            session,
            user=account,
            request=started.request,
            token=started.token,
            address_taken=started.address_taken,
        )
    except EmailChangeDeliveryUnavailable as exc:
        session.rollback()
        logger.error("Login email change requested but email delivery is not configured")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Email delivery is not set up for this organization, so no link can be sent.",
        ) from exc
    except EmailDeliveryError as exc:
        session.rollback()
        logger.warning("Login email change link could not be sent: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The confirmation email could not be sent. Try again shortly.",
        ) from exc


def check_start_rate(account_id: uuid.UUID, request: Request) -> None:
    """Count a start against the account's and the caller's limits.

    Called before anything is checked, a password included, so the form
    cannot be used to guess one.
    """
    check_rate(
        "email-change",
        (
            (f"user:{account_id}", 86400, _PER_ACCOUNT_PER_DAY),
            (f"ip:{client_address(request)}", 3600, _PER_IP_PER_HOUR),
        ),
    )


def start_and_deliver(
    session: Session, *, account: User, new_email: str, requester: AuthUser, request: Request
) -> StartedChange:
    """Start a change for ``account``, email the new address, and audit it. The caller commits.

    The caller has already counted it with :func:`check_start_rate`. An
    address that already has an account gets a notice instead of the link,
    and the requester gets the same answer either way.
    """
    try:
        started = start_email_change(
            session,
            user=account,
            new_email=new_email,
            requested_by_user_id=uuid.UUID(requester.user_id),
        )
    except EmailChangeError as exc:
        raise email_change_http_error(exc) from exc
    _deliver(session, account=account, started=started)
    record_event(
        session=session,
        event_type="auth.email_change.requested",
        actor=requester,
        target_type="user",
        target_id=str(account.id),
        ip_address=client_address(request),
        user_agent=request.headers.get("user-agent"),
        details={
            "new_email": started.request.new_email,
            "by_administrator": started.request.by_administrator,
        },
        required=True,
        defer_commit=True,
    )
    return started


__all__ = ["check_rate", "check_start_rate", "email_change_http_error", "start_and_deliver"]
