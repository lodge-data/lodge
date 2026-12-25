"""Admin user management route facade."""

from __future__ import annotations

from backend.api.admin_users.common import _actor_user_id, actor_user_id
from backend.api.admin_users.create import UserCreateResponse, create_user
from backend.api.admin_users.listing import PaginatedUsersResponse, get_user, list_users
from backend.api.admin_users.password_setup import (
    PasswordSetupLinkResponse,
    issue_user_password_setup_link,
)
from backend.api.admin_users.router import router
from backend.api.admin_users.sessions import revoke_user_sessions
from backend.api.admin_users.update import delete_user, update_user

__all__ = [
    "PaginatedUsersResponse",
    "PasswordSetupLinkResponse",
    "UserCreateResponse",
    "_actor_user_id",
    "actor_user_id",
    "create_user",
    "delete_user",
    "get_user",
    "issue_user_password_setup_link",
    "list_users",
    "revoke_user_sessions",
    "router",
    "update_user",
]
