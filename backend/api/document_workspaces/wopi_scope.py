"""Restore the signed editor user's organization before reading private workspaces."""

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.deps import get_session, verify_project_access
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.wopi.tokens import WopiSessionClaims
from backend.models.access.users import User


@contextmanager
def wopi_session(claims: WopiSessionClaims) -> Iterator[Session]:
    # Collabora calls server-to-server: it has the scoped editor token, with
    # neither a browser cookie nor the selected project's tenant header.
    with (
        tenant_scope(None),
        principal_scope(AccessPrincipal("user", str(claims.user_id))),
        selected_branch_scope(claims.project_branch_id),
    ):
        with get_session() as control:
            person = control.get(User, claims.user_id)
            if person is None or not person.is_active:
                raise HTTPException(401, "session principal is inactive")
            user = AuthUser(
                user_id=str(person.id),
                email=person.email,
                display_name=person.display_name,
                is_admin=person.is_admin,
                tenant_id=person.tenant_id,
            )
            project = verify_project_access(
                control,
                claims.project_id,
                user,
                capability="asset.write.content"
                if claims.mode == "write"
                else "asset.read.content",
                detail="document workspace not found",
            )
            tenant_id = project.tenant_id
            is_admin = person.is_admin
        # A fresh transaction starts with its complete identity. Changing the
        # principal or organization on an already governed transaction is refused.
        with (
            tenant_scope(tenant_id),
            principal_scope(AccessPrincipal("user", str(claims.user_id), system_admin=is_admin)),
            get_session() as session,
        ):
            yield session
