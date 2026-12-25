"""
Local authentication provider (email + password).

Uses bcrypt for password hashing and the shared token machinery from
tokens.py for JWT issuance, validation, refresh, and revocation.
"""

import asyncio
import logging
import uuid
from typing import Optional

import bcrypt
from sqlmodel import Session, select

import backend.core.auth.tokens as tokens
from backend.core.auth.base import AuthProvider, AuthToken, AuthUser
from backend.core.db.session import get_control_session
from backend.models.access.users import User

logger = logging.getLogger(__name__)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode(), hashed.encode())


class LocalAuthProvider(AuthProvider):
    def __init__(self, session_factory, *, control_session_factory=get_control_session):
        self._session_factory = session_factory
        self._control_session_factory = control_session_factory

    def _get_session(self) -> Session:
        return self._session_factory()

    async def authenticate(self, credential: str, secret: str) -> Optional[AuthToken]:
        with self._get_session() as session:
            statement = select(User).where(
                User.email == credential,
                User.is_active == True,  # noqa: E712
            )
            user = session.exec(statement).first()
            if user is None or not user.hashed_password:
                return None
            if not verify_password(secret, user.hashed_password):
                return None
            return tokens.issue_token_pair(user)

    async def validate_access_token(self, token: str) -> Optional[AuthUser]:
        token_user = await tokens.validate_access_token(token)
        if token_user is None:
            return None
        if token_user.principal_kind != "user":
            return token_user
        try:
            user_id = uuid.UUID(token_user.user_id)
        except ValueError:
            return None
        # Every authenticated request passes here: off the event loop, so a
        # slow checkout stalls only this request, and on the control pool.
        return await asyncio.to_thread(self._active_user, user_id)

    def _active_user(self, user_id: uuid.UUID) -> Optional[AuthUser]:
        with self._control_session_factory() as session:
            user = session.get(User, user_id)
            if user is None or not user.is_active:
                return None
            return AuthUser(
                user_id=str(user.id),
                email=user.email,
                display_name=user.display_name,
                is_admin=user.is_admin,
                tenant_id=user.tenant_id,
                force_password_change=bool(user.force_password_change),
            )

    async def refresh(self, refresh_token: str) -> Optional[AuthToken]:
        return await tokens.refresh_token_pair(refresh_token, self._session_factory)

    async def revoke(self, token: str) -> bool:
        return await tokens.revoke(token)
