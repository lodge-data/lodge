"""External apps: frontends the owner builds on the Lodge SDKs, registered in a project.

An external app has no bundle and no App Workspace. It is the pair of a public
app id (``lapp_`` and 128 random bits, stored as is: it identifies the app and
is meant to ship in browser code) and an access policy. Its reads go through
the same public routes, principal, lanes, budget and caching as a hosted app,
under ``/public-apps/{app id}``.

Its users must sign in with the owner's identity provider unless the owner
explicitly chose anonymous access. A registered app without an access policy is
never served: the policy is created with the app, and its absence fails closed.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.security.tokens import generate_plaintext
from backend.core.utils.datetime import utc_now
from backend.models.workspaces.public_app_access import ExternalApp, PublicAppAccessPolicy
from backend.modules.public_apps.access import ACCESS_LINK, sign_in_policy
from backend.modules.public_apps.access_values import (
    CONTROL_CHARACTERS,
    InvalidPublicAppAccess,
    https_origin,
    string_list,
    text_value,
)
from backend.modules.public_apps.service import (
    APP_KIND_EXTERNAL,
    PublicAppScope,
    PublicAppUnavailable,
    check_release,
)
from backend.modules.public_apps.sources import live_source_projects

EXTERNAL_APP_ID_PREFIX = "lapp_"
_APP_ID = re.compile(r"^lapp_[0-9a-f]{32}$")
MAX_ALLOWED_ORIGINS = 20
MAX_NAME_CHARS = 200
#: Plain-http origins a developer may add for local development only.
_LOCAL_DEVELOPMENT_ORIGIN = re.compile(r"^http://(?:localhost|127\.0\.0\.1)(?::([0-9]{1,5}))?/?$")


def is_external_app_id(value: Any) -> bool:
    return isinstance(value, str) and _APP_ID.fullmatch(value) is not None


def new_app_id() -> str:
    return generate_plaintext(prefix=EXTERNAL_APP_ID_PREFIX, random_bytes=16)


def allowed_origin(value: Any) -> str:
    """An exact https origin, or an explicitly added http localhost origin."""

    raw = text_value(value, field="Allowed origin", max_chars=300)
    local = _LOCAL_DEVELOPMENT_ORIGIN.fullmatch(raw.lower())
    if local is not None:
        port = local.group(1)
        if port is not None and not 0 < int(port) < 65536:
            raise InvalidPublicAppAccess(f"{raw} has an invalid port.")
        return raw.lower().rstrip("/")
    return https_origin(raw, field="Allowed origin")


def validate_allowed_origins(value: Any) -> list[str]:
    items = string_list(value, field="Allowed origins", max_items=MAX_ALLOWED_ORIGINS)
    return list(dict.fromkeys(allowed_origin(item) for item in items))


def validate_name(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidPublicAppAccess("Name the app.")
    name = " ".join(value.split())
    if len(name) > MAX_NAME_CHARS or CONTROL_CHARACTERS.search(name.replace(" ", "")):
        raise InvalidPublicAppAccess(
            f"The name must be at most {MAX_NAME_CHARS} printable characters."
        )
    return name


def create_external_app(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    name: str,
    allowed_origins: list[str],
    actor_id: uuid.UUID,
) -> ExternalApp:
    """Register an app. The caller stores its access policy in the same transaction."""

    row = ExternalApp(
        tenant_id=tenant_id,
        project_id=project_id,
        name=name,
        app_id=new_app_id(),
        allowed_origins=allowed_origins,
        created_by=actor_id,
    )
    session.add(row)
    session.flush()
    return row


def project_external_apps(session: Session, project_id: uuid.UUID) -> list[ExternalApp]:
    return list(
        session.scalars(
            select(ExternalApp)
            .where(
                col(ExternalApp.project_id) == project_id,
                col(ExternalApp.revoked_at).is_(None),
            )
            .order_by(col(ExternalApp.created_at))
        )
    )


def project_external_app(
    session: Session, project_id: uuid.UUID, external_app_id: uuid.UUID, *, for_update: bool = False
) -> ExternalApp | None:
    statement = select(ExternalApp).where(
        col(ExternalApp.id) == external_app_id,
        col(ExternalApp.project_id) == project_id,
        col(ExternalApp.revoked_at).is_(None),
    )
    return session.scalar(statement.with_for_update() if for_update else statement)


def revoke_external_app(session: Session, row: ExternalApp, *, actor_id: uuid.UUID) -> None:
    row.revoked_at = utc_now()
    row.revoked_by = actor_id
    session.add(row)
    session.flush()


def external_app_origins(session: Session, app_id: str) -> tuple[str, ...]:
    """The web origins a live external app allows; none for an unknown or revoked id.

    One narrow read, for the CORS layer; the routes check the app in full.
    """

    if not is_external_app_id(app_id):
        return ()
    origins = session.scalar(
        select(ExternalApp.allowed_origins).where(
            col(ExternalApp.app_id) == app_id, col(ExternalApp.revoked_at).is_(None)
        )
    )
    return tuple(origins or ())


def resolve_external_app(session: Session, app_id: str) -> PublicAppScope:
    """The live external app ``app_id`` names, or :class:`PublicAppUnavailable`."""

    if not is_external_app_id(app_id):
        raise PublicAppUnavailable("malformed app id")
    found = session.execute(
        select(ExternalApp, PublicAppAccessPolicy)
        .outerjoin(
            PublicAppAccessPolicy,
            col(PublicAppAccessPolicy.external_app_id) == col(ExternalApp.id),
        )
        .where(col(ExternalApp.app_id) == app_id)
    ).first()
    if found is None:
        raise PublicAppUnavailable("unknown app id")
    row, access = found[0], found[1]
    if row.revoked_at is not None:
        raise PublicAppUnavailable("revoked")
    if access is None:
        raise PublicAppUnavailable("no access policy")
    check_release(session, project_id=row.project_id, tenant_id=row.tenant_id, access=access)
    policy = sign_in_policy(access)
    if policy is None and access.mode != ACCESS_LINK:
        raise PublicAppUnavailable("sign-in policy incomplete")
    return PublicAppScope(
        publication_id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        display_name=row.name,
        kind=APP_KIND_EXTERNAL,
        sign_in=policy,
        mode=access.mode,
        source_project_ids=live_source_projects(
            session, app_id=row.id, project_id=row.project_id, tenant_id=row.tenant_id
        ),
    )


__all__ = [
    "EXTERNAL_APP_ID_PREFIX",
    "allowed_origin",
    "create_external_app",
    "external_app_origins",
    "is_external_app_id",
    "new_app_id",
    "project_external_app",
    "project_external_apps",
    "resolve_external_app",
    "revoke_external_app",
    "validate_allowed_origins",
    "validate_name",
]
