"""Restore a signed blob capability's live viewer without widening its scope."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from backend.core.auth.base import AuthUser
from backend.core.db.session import get_session
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    principal_scope,
)
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.access.api_keys import ApiKey
from backend.models.access.service_accounts import ServiceAccount
from backend.models.access.users import User
from backend.modules.api_keys.service_tokens import is_expired


class BlobViewerUnavailable(PermissionError):
    """The original capability holder is no longer admitted."""


class ViewerBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    user: AuthUser
    active_tenant: UUID | None
    branch: UUID | None
    api_key_id: UUID | None
    key_owner_is_admin: bool = False
    delegated_project_authority: bool = False
    public_app: dict[str, Any] | None


def capture_viewer_binding(user: AuthUser) -> dict[str, Any]:
    from backend.modules.public_apps.media_scope import capture_public_app_media_binding

    principal = get_access_principal()
    if principal is None or (principal.kind, principal.principal_id) != (
        user.principal_kind,
        user.user_id,
    ):
        raise BlobViewerUnavailable("Viewer does not match the admitted request")
    binding = ViewerBinding(
        user=user,
        active_tenant=get_tenant_id(),
        branch=current_project_branch_id(),
        api_key_id=user.api_key_id,
        key_owner_is_admin=user.key_owner_is_admin,
        delegated_project_authority=user.delegated_project_authority,
        public_app=capture_public_app_media_binding(),
    )
    if binding.public_app is None and user.principal_kind not in {"user", "service_account"}:
        raise BlobViewerUnavailable("Application media requires its admitted viewer scope")
    return binding.model_dump(mode="json")


def binding_ttl(binding: dict[str, Any], maximum: int) -> int:
    """An app URL cannot extend the credential that admitted its viewer."""
    captured = ViewerBinding.model_validate(binding)
    if captured.public_app is None:
        return maximum
    expiry = captured.public_app.get("credential_expires_at")
    if expiry is None:
        return maximum
    if not isinstance(expiry, str):
        raise BlobViewerUnavailable("Invalid viewer credential expiry")
    deadline = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
    if deadline.tzinfo is None:
        raise BlobViewerUnavailable("Invalid viewer credential expiry")
    remaining = int((deadline - datetime.now(timezone.utc)).total_seconds())
    if remaining < 1:
        raise BlobViewerUnavailable("Viewer credential expired")
    return min(maximum, remaining)


def _intersect_projects(
    original: list[UUID] | None, current: list[str] | None
) -> list[UUID] | None:
    live = None if current is None else {UUID(identifier) for identifier in current}
    if original is None:
        return None if live is None else sorted(live)
    return sorted(set(original) if live is None else set(original) & live)


def _live_regular(binding: ViewerBinding) -> AuthUser:
    original = binding.user
    account: ServiceAccount | None = None
    actor: User | None = None
    with get_session() as session:
        identifier = UUID(original.user_id)
        if original.principal_kind == "user":
            actor = session.get(User, identifier)
            if actor is None or not actor.is_active or actor.tenant_id != original.tenant_id:
                raise BlobViewerUnavailable("Viewer is unavailable")
            is_admin = bool(actor.is_admin) and original.is_admin
        elif original.principal_kind == "service_account":
            account = session.get(ServiceAccount, identifier)
            if (
                account is None
                or account.deactivated_at is not None
                or account.tenant_id != original.tenant_id
                or binding.api_key_id is None
            ):
                raise BlobViewerUnavailable("Viewer is unavailable")
            is_admin = False
        else:
            raise BlobViewerUnavailable("Viewer is unavailable")
        scopes = original.granted_scopes
        projects = original.granted_project_ids
        if binding.api_key_id is not None:
            key = session.get(ApiKey, binding.api_key_id)
            now = datetime.now(timezone.utc)
            if (
                key is None
                or key.revoked_at is not None
                or is_expired(key.expires_at, now=now)
                or is_expired(key.rotation_grace_until, now=now)
                or (key.rate_limit_per_minute is not None and key.rate_limit_per_minute <= 0)
                or (key.tenant_id is not None and key.tenant_id != original.tenant_id)
                or (key.user_id if original.principal_kind == "user" else key.service_account_id)
                != identifier
            ):
                raise BlobViewerUnavailable("Viewer credential is unavailable")
            scopes = sorted(set(scopes or []) & set(key.scopes))
            if original.principal_kind == "service_account":
                assert account is not None
                scopes = sorted(set(scopes) & set(account.scopes))
            projects = _intersect_projects(projects, key.project_ids)
            is_admin = is_admin and projects is None
        return original.model_copy(
            update={
                "is_admin": is_admin,
                "granted_scopes": scopes,
                "granted_project_ids": projects,
                "api_key_id": binding.api_key_id,
                "key_owner_is_admin": (
                    binding.key_owner_is_admin
                    and original.principal_kind == "user"
                    and actor is not None
                    and bool(actor.is_admin)
                    and projects is not None
                ),
                "delegated_project_authority": binding.delegated_project_authority,
            }
        )


@contextmanager
def viewer_binding_scope(verified_binding: dict[str, Any]) -> Iterator[AuthUser]:
    """Accept only claims authenticated by the purpose-specific token verifier."""
    try:
        binding = ViewerBinding.model_validate(verified_binding)
        if binding.public_app is not None:
            from backend.modules.public_apps.media_scope import (
                PublicAppMediaUnavailable,
                public_app_media_read_scope,
            )

            try:
                with public_app_media_read_scope(binding.public_app) as viewer:
                    if (
                        viewer.user_id != binding.user.user_id
                        or viewer.principal_kind != binding.user.principal_kind
                    ):
                        raise BlobViewerUnavailable("Viewer does not match the capability")
                    yield viewer
            except PublicAppMediaUnavailable as exc:
                raise BlobViewerUnavailable("Application viewer is unavailable") from exc
            return
        with tenant_scope(binding.active_tenant), selected_branch_scope(binding.branch):
            live = _live_regular(binding)
            principal = AccessPrincipal(
                live.principal_kind,
                live.user_id,
                system_admin=bool(live.is_admin and live.tenant_id is None),
            )
            with principal_scope(principal):
                yield live
    except (ValueError, TypeError, KeyError) as exc:
        raise BlobViewerUnavailable("Invalid viewer binding") from exc
