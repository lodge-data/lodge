"""``require_tenant_capability`` -- the named replacement for ``require_admin``.

``require_admin`` asked one boolean, ``users.is_admin``, for all 281 administrative
route gates in the product. An operator could not be given the audit log without
also being given user management, tenant settings, retention policy, and every
other admin surface, because there was only ever one answer to give.

This asks for a named tenant capability instead. Two properties make converting a
route safe, and both are deliberate:

* **403, not 404.** Project surfaces answer 404 so a caller cannot learn that a
  project exists. An administrative surface is not secret -- the caller already
  knows the tenant they are signed into -- and a 404 there would turn every
  permissions problem into a confusing "not found". This matches what
  ``require_admin`` already returned, so no client behaviour changes.
* **``users.is_admin`` short-circuits.** That is exactly what ``require_admin``
  asked, so a converted route admits precisely who it admitted before -- by
  construction, not by relying on a grant row having been seeded. Tenant grants
  are ADDITIVE on top, so an operator can compose a narrower tenant role for
  somebody who is not an admin.

The first version of this resolved grants ONLY, and locked out every tenant admin
whose grant had not been seeded. Two records of one authority diverge; the
short-circuit means the divergence can only keep people out of the NEW capability
vocabulary, never out of their own tenant.

Deleting ``is_admin`` is a later step and needs the grant to be provably complete
first. Reading the boolean live has a second benefit until then: revocation is
immediate, with no reconciliation to get wrong.
"""

from __future__ import annotations

import uuid
from typing import Awaitable, Callable, Literal, overload

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from backend.api.auth.dependencies import get_current_user
from backend.api.public_contract import match_public_operation
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import TENANT_CAPABILITIES
from backend.core.authz.tenant_capabilities import (
    caller_tenant_capabilities as caller_tenant_capabilities,
)
from backend.core.authz.tenant_capabilities import (
    has_tenant_capability as has_tenant_capability,
)
from backend.core.authz.tenant_capabilities import (
    is_administrator as is_administrator,
)
from backend.core.authz.tenant_capabilities import (
    owner_tenant_capabilities as _owner_tenant_capabilities,
)
from backend.modules.permissions.data_access.tenant_read import (
    TenantCapabilityRevoked,
    enter_tenant_capability_read,
)


@overload
def require_tenant_capability(
    capability: str, *, read_tenant_records: Literal[False] = False
) -> Callable[..., AuthUser]: ...


@overload
def require_tenant_capability(
    capability: str, *, read_tenant_records: Literal[True]
) -> Callable[..., Awaitable[AuthUser]]: ...


def require_tenant_capability(
    capability: str, *, read_tenant_records: bool = False
) -> Callable[..., AuthUser] | Callable[..., Awaitable[AuthUser]]:
    """Require a tenant-scoped capability, or 403.

    ``read_tenant_records`` is for routes whose job is to report or act on the
    tenant's records: once the capability check passes, every database transaction
    the request opens reads every project of the tenant, through a receipt the
    database verifies (``backend.modules.permissions.data_access.tenant_read``). Never
    set it on a route that only edits settings.

    Usage::

        @router.get("/admin/thing")
        def read_thing(user: AuthUser = Depends(require_tenant_capability("tenant.settings.read"))):
            ...
    """
    if capability not in TENANT_CAPABILITIES:
        # Validated when the endpoint is DECLARED, not when it is called, exactly
        # as require_scopes does. A misspelled capability would otherwise admit
        # nobody and read as a permissions bug at request time; and a
        # PROJECT-scoped name here would admit nobody too, because tenant grants
        # can never carry one.
        raise ValueError(
            f"Endpoint declared unknown tenant capability {capability!r}. "
            f"Valid tenant capabilities: {sorted(TENANT_CAPABILITIES)}"
        )

    def _refuse() -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            # Names the capability because this is a tenant-admin surface: the
            # caller administers the tenant and telling them which authority
            # they lack is actionable, not an enumeration oracle. Contrast the
            # agent tools, which deliberately withhold the vocabulary.
            detail=f"This action requires the {capability} capability",
        )

    def _dependency(user: AuthUser = Depends(get_current_user)) -> AuthUser:
        if not has_tenant_capability(user, capability):
            raise _refuse()
        return user

    if not read_tenant_records:
        return _dependency

    # Async, so the scope is set in the request's own context and the endpoint and
    # every session it opens see it. The capability lookup runs off the event loop.
    async def _reading_dependency(user: AuthUser = Depends(get_current_user)) -> AuthUser:
        if not await run_in_threadpool(has_tenant_capability, user, capability):
            raise _refuse()
        enter_tenant_capability_read(uuid.UUID(str(user.user_id)), capability)
        return user

    return _reading_dependency


def register_tenant_capability_refusal(app: FastAPI) -> None:
    """Answer a capability revoked after the route check with the 403 that check gives."""

    @app.exception_handler(TenantCapabilityRevoked)
    async def _revoked(_request: Request, exc: TenantCapabilityRevoked) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_403_FORBIDDEN, content={"detail": str(exc)})


def require_administrator(actor: AuthUser, *, action: str) -> None:
    """Require the reserved ``tenant.administer`` capability, or 403.

    For actions whose author can become an administrator, or read everything, by
    performing them: writing the tenant's SSO configuration or SCIM mappings,
    routing model or mail traffic, changing admin status, taking over an account,
    subscribing to every project's events. Narrower tenant grants are
    deliberately not enough; holding them must not be a path to administrator.

    ``get_current_user`` suppresses ``is_admin`` for project-scoped API keys and
    ``caller_tenant_capabilities`` resolves none for them, so a key is refused.
    """
    if not is_administrator(actor):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Only an administrator can {action}",
        )


def require_project_confined_tenant_capability(capability: str) -> Callable[..., AuthUser]:
    """``require_tenant_capability``, also admitting a project-scoped key in its projects.

    Browser sessions and unrestricted keys are gated exactly as by
    ``require_tenant_capability``. A project-scoped key is admitted when its
    OWNER holds ``capability`` in the key's home tenant, and stays a
    project-scoped principal: the route's ``verify_project_access`` and peers
    consult the allowlist first, so the key exercises the owner's authority
    inside its granted projects and nowhere else.

    Only routes that confine every read and write to the resource's project may
    use this; the access contract pins that list against the route inventory.
    The key is also refused on any operation outside the reviewed public
    manifest, because only manifest operations carry enforced scopes: an
    unpublished GET would otherwise hand the owner's authority to a key with
    no scope at all.
    """
    tenant_gate = require_tenant_capability(capability)

    def _dependency(request: Request, user: AuthUser = Depends(get_current_user)) -> AuthUser:
        if getattr(user, "granted_project_ids", None) is None:
            return tenant_gate(user)
        if (
            match_public_operation(
                request.method, request.url.path, request.scope.get("path_params")
            )
            is None
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This operation is not available to project-scoped API keys.",
            )
        # A view-as principal of a real administrator carries their admin flag so
        # the project shows what they see, never their tenant authority: the
        # viewer only holds access administration in this project.
        if user.key_owner_is_admin and user.view_as_user_id is None:
            return user
        if capability not in _owner_tenant_capabilities(user, tenant_id=user.tenant_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"This action requires the {capability} capability",
            )
        return user

    return _dependency


# Every dependency factory that gates a route on a tenant capability. Access
# contracts read gates by name, so they share this set instead of each listing it.
TENANT_CAPABILITY_GATES = frozenset(
    {"require_tenant_capability", "require_project_confined_tenant_capability"}
)


__all__ = [
    "TENANT_CAPABILITY_GATES",
    "caller_tenant_capabilities",
    "has_tenant_capability",
    "is_administrator",
    "require_administrator",
    "require_project_confined_tenant_capability",
    "require_tenant_capability",
]
