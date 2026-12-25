"""Public mailbox recovery for local organization members."""

import logging
import uuid
from urllib.parse import quote

from fastapi import HTTPException
from sqlalchemy import func
from sqlmodel import col, select

from backend.config import settings
from backend.core.auth.password_setup import issue_password_setup_token
from backend.core.clients.fixed_window import count_in_window
from backend.core.db.session import get_session
from backend.core.enterprise_hooks import oidc_available
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation, Message
from backend.models.tenants.tenants import Tenant
from backend.modules.communications.onboarding_email import send_password_reset_email

logger = logging.getLogger(__name__)


def check_reset_rate(email: str, ip: str) -> None:
    for identifier, window, limit in (
        (f"ip:{ip}", 3600, settings.self_serve_signup_requests_per_hour_ip),
        (f"email:{email}", 86400, settings.self_serve_signup_requests_per_day_email),
    ):
        try:
            result = count_in_window("password-reset", [identifier], window_seconds=window)
        except Exception as exc:
            raise HTTPException(503, "Password recovery is temporarily unavailable.") from exc
        if result.counts[0] > limit:
            raise HTTPException(
                429, "Try again later.", headers={"Retry-After": str(result.resets_in)}
            )


def deliver_reset(email: str, host_tenant: uuid.UUID | None) -> None:
    """Lookup and delivery both happen after the generic response is sent."""
    if oidc_available():
        return
    try:
        with get_session() as session:
            user = session.exec(
                select(User)
                .join(Tenant, Tenant.id == User.tenant_id)
                .where(
                    func.lower(User.email) == email,
                    col(User.is_active).is_(True),
                    User.auth_provider == "local",
                    Tenant.status == "active",
                    col(Tenant.deleted_at).is_(None),
                )
            ).one_or_none()
            if user is None or (host_tenant is not None and user.tenant_id != host_tenant):
                return
            token, row = issue_password_setup_token(
                session, user=user, created_by_user_id=None, reset=True
            )
            path = "/set-password"
            if user.hashed_password is None:
                first = session.exec(
                    select(Conversation)
                    .join(Message, Message.conversation_id == Conversation.id)
                    .where(
                        Conversation.user_id == user.id,
                        Conversation.tenant_id == user.tenant_id,
                        col(Message.metadata_json)["signup_prompt"].as_boolean().is_(True),
                    )
                ).first()
                if first:
                    target = f"/projects/{first.project_id}/research?conversation={first.id}"
                    path += "?next=" + quote(target, safe="")
            if send_password_reset_email(
                session, user=user, path=f"{path}#token={token}", expires_at=row.expires_at
            ):
                session.commit()
            else:
                logger.error("Password reset sender or public origin unavailable")
                session.rollback()
    except Exception:
        logger.exception("Password reset delivery failed")
