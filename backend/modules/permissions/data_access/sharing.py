"""Narrow receipts for one asset's canonical recipient configuration."""

import json
import uuid
from typing import Any, Literal

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import get_access_principal
from backend.core.project_branches.namespace import assert_main_branch_external_mutation
from backend.models.access.users import User
from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction

RecipientKind = Literal["user", "group", "role", "guest", "service_account"]
GeneralAccess = Literal["restricted", "project_view", "project_edit"]


def owns_private_item(
    session: Session, project_id: uuid.UUID, kind: str, asset_id: uuid.UUID
) -> bool:
    """The caller owns this item in their My files; owners manage its sharing, as in Drive."""
    principal = get_access_principal()
    if principal is None or principal.kind != "user":
        return False
    owner = session.scalar(
        text("SELECT lodge_library_item_owner(:p, :kind, :asset)"),
        {"p": project_id, "kind": kind, "asset": asset_id},
    )
    return owner is not None and str(owner) == principal.principal_id


def _actor(
    session: Session, project_id: uuid.UUID, actor_id: uuid.UUID, kind: str, asset_id: uuid.UUID
) -> bool:
    """Admit the current person; True when they hold the project's sharing capability.

    Otherwise they are admitted only as the owner of the item in their My files.
    """
    principal = get_access_principal()
    person = session.get(User, actor_id)
    if (
        principal is None
        or principal.kind != "user"
        or principal.principal_id != str(actor_id)
        or person is None
        or not person.is_active
    ):
        raise PermissionError("A current authenticated person must manage sharing")
    actor = AuthUser(
        user_id=str(person.id),
        email=person.email,
        display_name=person.display_name,
        tenant_id=person.tenant_id,
        is_admin=person.is_admin,
    )
    authorization = resolve_project_authz(session, project_id, actor)
    if authorization is None:
        raise PermissionError("Project sharing permission is required")
    if authorization.can("asset.share.override"):
        return True
    if owns_private_item(session, project_id, kind, asset_id):
        return False
    raise PermissionError("Project sharing permission is required")


def sharing_state(
    session: Session, project_id: uuid.UUID, kind: str, asset_id: uuid.UUID, actor_id: uuid.UUID
) -> dict[str, Any]:
    _actor(session, project_id, actor_id, kind, asset_id)
    authorize_admin_transaction(
        session, project_id, actor_id, operation="sharing.read", targets=[f"{kind}:{asset_id}"]
    )
    return session.scalar(
        text("SELECT lodge_asset_sharing(:p,:kind,:asset)"),
        {"p": project_id, "kind": kind, "asset": asset_id},
    )


def update_sharing(
    session: Session,
    project_id: uuid.UUID,
    kind: str,
    asset_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    expected_revision: str,
    general_access: GeneralAccess,
    recipients: list[dict[str, str]],
) -> dict[str, Any]:
    assert_main_branch_external_mutation("Asset sharing")
    governs = _actor(session, project_id, actor_id, kind, asset_id)
    # Owners share with the project's people, groups and roles. Reaching guests
    # and service accounts stays with the project's sharing administrators.
    if not governs and any(
        recipient.get("principal_kind") in ("guest", "service_account") for recipient in recipients
    ):
        raise PermissionError("Sharing with guests or service accounts needs sharing permission")
    arguments = session.scalar(
        text("SELECT encode(digest(CAST(:value AS jsonb)::text,'sha256'),'hex')"),
        {"value": json.dumps({"general_access": general_access, "recipients": recipients})},
    )
    authorize_admin_transaction(
        session,
        project_id,
        actor_id,
        operation="sharing.write",
        targets=[f"{kind}:{asset_id}:{expected_revision}:{arguments}"],
    )
    return session.scalar(
        text(
            "SELECT lodge_update_asset_sharing(:p,:kind,:asset,:revision,:general_access,"
            "CAST(:recipients AS jsonb))"
        ),
        {
            "p": project_id,
            "kind": kind,
            "asset": asset_id,
            "revision": expected_revision,
            "general_access": general_access,
            "recipients": json.dumps(recipients),
        },
    )


def sharing_options(
    session: Session,
    project_id: uuid.UUID,
    kind: str,
    asset_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    principal_kind: RecipientKind | None,
    query: str,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    _actor(session, project_id, actor_id, kind, asset_id)
    authorize_admin_transaction(
        session, project_id, actor_id, operation="sharing.read", targets=[f"{kind}:{asset_id}"]
    )
    # The ordinary picker searches people and groups together. Each type keeps
    # its own page, so a large directory cannot hide the smaller group list.
    if principal_kind is None:
        pages = [
            _recipient_page(session, project_id, kind, asset_id, choice, query, limit, offset)
            for choice in ("user", "group")
        ]
        return {
            "options": sorted(
                [option for page in pages for option in page["options"]],
                key=lambda option: (
                    option["label"].casefold(),
                    option["principal_kind"],
                    option["principal_id"],
                ),
            ),
            "total": sum(page["total"] for page in pages),
            "has_more": any(page["total"] > offset + limit for page in pages),
        }
    return _recipient_page(
        session, project_id, kind, asset_id, principal_kind, query, limit, offset
    )


def _recipient_page(session, project_id, kind, asset_id, principal_kind, query, limit, offset):
    return session.scalar(
        text(
            "SELECT lodge_asset_sharing_options(:p,:kind,:asset,:principal,:query,:limit,:offset)"
        ),
        {
            "p": project_id,
            "kind": kind,
            "asset": asset_id,
            "principal": principal_kind,
            "query": query,
            "limit": limit,
            "offset": offset,
        },
    )


def sharing_jobs(
    session: Session,
    project_id: uuid.UUID,
    kind: str,
    asset_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    work_id: uuid.UUID | None = None,
    limit: int = 25,
    offset: int = 0,
) -> dict[str, Any]:
    _actor(session, project_id, actor_id, kind, asset_id)
    authorize_admin_transaction(
        session, project_id, actor_id, operation="sharing.jobs.read", targets=[f"{kind}:{asset_id}"]
    )
    return session.scalar(
        text("SELECT lodge_asset_sharing_jobs(:p,:kind,:asset,:work,:limit,:offset)"),
        {
            "p": project_id,
            "kind": kind,
            "asset": asset_id,
            "work": work_id,
            "limit": limit,
            "offset": offset,
        },
    )


def control_sharing_job(
    session: Session,
    project_id: uuid.UUID,
    kind: str,
    asset_id: uuid.UUID,
    actor_id: uuid.UUID,
    work_id: uuid.UUID,
    action: Literal["cancel", "retry"],
) -> bool:
    assert_main_branch_external_mutation("Asset sharing job control")
    _actor(session, project_id, actor_id, kind, asset_id)
    authorize_admin_transaction(
        session,
        project_id,
        actor_id,
        operation=f"sharing.jobs.{action}",
        targets=[f"{kind}:{asset_id}:{work_id}"],
    )
    return bool(
        session.scalar(
            text("SELECT lodge_control_asset_sharing_job(:p,:kind,:asset,:work,:action)"),
            {"p": project_id, "kind": kind, "asset": asset_id, "work": work_id, "action": action},
        )
    )
