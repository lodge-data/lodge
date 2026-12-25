"""Refresh retained agent credentials without widening their original authority."""

import uuid
from datetime import datetime, timezone

from backend.core.auth.base import AuthUser
from backend.models.access.api_keys import ApiKey
from backend.models.access.service_accounts import ServiceAccount
from backend.modules.api_keys.service_tokens import is_expired


def credential_is_current(session, caller: AuthUser) -> bool:
    if caller.api_key_id is None:
        return caller.principal_kind == "user"
    key = session.get(ApiKey, caller.api_key_id)
    now = datetime.now(timezone.utc)
    if (
        key is None
        or key.revoked_at is not None
        or is_expired(key.expires_at, now=now)
        or is_expired(key.rotation_grace_until, now=now)
        or (key.rate_limit_per_minute is not None and key.rate_limit_per_minute <= 0)
        or (key.tenant_id is not None and key.tenant_id != caller.tenant_id)
    ):
        return False
    owner_id = key.user_id if caller.principal_kind == "user" else key.service_account_id
    if str(owner_id) != caller.user_id:
        return False
    scopes = set(key.scopes)
    if caller.principal_kind == "service_account":
        account = session.get(ServiceAccount, owner_id)
        if (
            account is None
            or account.deactivated_at is not None
            or (key.tenant_id is not None and account.tenant_id != key.tenant_id)
        ):
            return False
        scopes &= set(account.scopes)
    # An admitted run may depend on any original scope. Stop it on reduction;
    # a newly authenticated run can continue with the remaining scopes.
    if caller.granted_scopes is None or not set(caller.granted_scopes) <= scopes:
        return False
    if key.project_ids is not None:
        projects = set()
        for value in key.project_ids:
            try:
                projects.add(uuid.UUID(str(value)))
            except ValueError:
                continue  # Malformed entries never become unrestricted access.
        original = caller.granted_project_ids
        caller.granted_project_ids = sorted(
            projects if original is None else projects.intersection(original)
        )
        caller.key_owner_is_admin = caller.key_owner_is_admin or caller.is_admin
        caller.is_admin = False
    return True
