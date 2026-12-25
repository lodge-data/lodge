"""Point a source at a different login of the same service, keeping its setup.

The source keeps its name, chosen resources, schedule, pipeline and everything
already brought in; only whose login it reads (and writes) through changes.
This also moves a source off a pasted key onto a provider sign-in.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.accounts import (
    enforce_resource_config,
    require_account_access,
)
from backend.core.connectors.security.grants import bind_account
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ops.audit_log import record_event
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineTrigger
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.connector_pipelines.repository import syncs_connector
from backend.modules.project_branches.copy_on_write import ensure_working_copy

router = APIRouter()


class SwitchAccount(BaseModel):
    account_id: uuid.UUID
    #: Switch even though the new login can do less (named in the 409 detail).
    accept_reduced_access: bool = False


def lost_capabilities(
    session: Session,
    connector: ConnectorConfig,
    current: ConnectorAccount | None,
    new: ConnectorAccount,
) -> list[str]:
    """What the source can do now that it could not do through ``new``."""
    lost: list[str] = []
    if current is not None:
        lost.extend(
            f"action:{action}"
            for action in current.allowed_actions
            if action not in new.allowed_actions
        )
    # Scheduled, live and event-started runs use the login in the background,
    # acting as their pipeline's owner. A personal login serves only its own
    # owner's pipelines that way.
    if not new.background_enabled and runs_unattended(
        session,
        connector,
        other_than_owner=new.owner_user_id if new.audience == "personal" else None,
    ):
        lost.append("background")
    return lost


def runs_unattended(
    session: Session,
    connector: ConnectorConfig,
    *,
    other_than_owner: uuid.UUID | None = None,
) -> bool:
    """Whether an enabled automatic start's pipeline syncs this connection.

    With ``other_than_owner``, only pipelines owned by someone else count.
    """
    statement = (
        select(ManagedPipelineTrigger.id)
        .join(
            ManagedPipelineDefinition,
            col(ManagedPipelineDefinition.id) == col(ManagedPipelineTrigger.definition_id),
        )
        .where(ManagedPipelineDefinition.project_id == connector.project_id)
        .where(col(ManagedPipelineDefinition.archived_at).is_(None))
        .where(ManagedPipelineTrigger.enabled == True)  # noqa: E712
        .where(col(ManagedPipelineTrigger.trigger_type).in_(_UNATTENDED_STARTS))
        .where(syncs_connector(col(ManagedPipelineDefinition.id), connector.id))
    )
    if other_than_owner is not None:
        statement = statement.where(
            col(ManagedPipelineDefinition.owner_id).is_distinct_from(other_than_owner)
        )
    return session.exec(statement.limit(1)).first() is not None


_UNATTENDED_STARTS = ("interval", "cron", "stream", "connector_event")


@router.post("/{connector_id}/account")
def switch_connector_account(
    connector_id: uuid.UUID,
    body: SwitchAccount,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    actor_id = parse_actor(user)
    with get_session() as session:
        connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
        if connector is None:
            raise HTTPException(status_code=404, detail="Connector not found")
        # Changing whose login a source uses is a project edit; it never reads
        # or reveals the current login's credentials.
        verify_project_access(session, connector.project_id, user)
        verify_project_capability(
            session,
            connector.project_id,
            user,
            "asset.write.content",
            detail="Connector not found",
        )
        verify_project_irb_active(
            session, connector.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session,
            connector.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        result = switch_to_login(
            session,
            connector,
            body.account_id,
            logical_id=connector_id,
            actor=user,
            actor_id=actor_id,
            accept_reduced_access=body.accept_reduced_access,
        )
        session.commit()
        return result


def verify_switch_authority(session: Session, project_id: uuid.UUID, user: AuthUser) -> None:
    """The authority Switch login checks, for someone who is not the caller.

    A teammate answering a sign-in request switches the source on the asker's
    behalf, so the asker must still hold exactly what the route checks. Routes
    call these helpers inline so the API surface inventory can see each proof.
    """
    verify_project_access(session, project_id, user)
    verify_project_capability(
        session, project_id, user, "asset.write.content", detail="Connector not found"
    )
    verify_project_irb_active(
        session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    verify_project_export_controls(
        session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )


def check_login(
    session: Session,
    connector: ConnectorConfig,
    new: ConnectorAccount,
    *,
    actor_id: uuid.UUID,
) -> list[str]:
    """Every check a switch to ``new`` runs, without switching.

    Raises when ``actor_id`` may not use ``new`` for ``connector`` in its
    project or ``new`` cannot reach what the source reads. Returns what the
    source would no longer be able to do. Sign-in requests offer only the
    logins this passes with nothing lost, so an offered login always works.
    """
    require_account_access(
        session,
        new,
        tenant_id=connector.tenant_id,
        project_id=connector.project_id,
        actor_id=actor_id,
    )
    enforce_resource_config(new, dict(connector.config_json or {}))
    current = (
        session.get(ConnectorAccount, connector.account_id)
        if connector.account_id is not None
        else None
    )
    return lost_capabilities(session, connector, current, new)


def switch_to_login(
    session: Session,
    connector: ConnectorConfig,
    account_id: uuid.UUID,
    *,
    logical_id: uuid.UUID,
    actor: AuthUser,
    actor_id: uuid.UUID,
    accept_reduced_access: bool,
    activate_sign_in: bool = False,
    audit_details: dict | None = None,
) -> dict:
    """Bind ``connector`` to ``account_id`` once the login passes every check.

    ``actor_id`` must be allowed to use the new login in the project, and the
    login must reach everything the source already reads. ``logical_id`` is
    the source's id as callers name it; on a branch ``connector`` may be its
    working copy. With ``activate_sign_in``, ``actor_id``'s own login that a
    sign-in left waiting for a source is checked as active and, once every
    check passes, made active. Does not commit.
    """
    new = session.get(ConnectorAccount, account_id)
    if (
        new is None
        or new.tenant_id != connector.tenant_id
        or new.connector_type != connector.connector_type
    ):
        raise HTTPException(status_code=404, detail="Login not found")
    if new.id == connector.account_id:
        raise HTTPException(status_code=409, detail="The source already uses this login.")
    activating = activate_sign_in and new.status == "configuring" and new.owner_user_id == actor_id
    # Checked as it would be once active; nothing changes until every check passes.
    checked = new.model_copy(update={"status": "active"}) if activating else new
    lost = check_login(session, connector, checked, actor_id=actor_id)
    if lost and not accept_reduced_access:
        raise HTTPException(
            status_code=409,
            detail={"reason": "reduced_access", "lost": lost},
        )
    if activating:
        new.status = "active"
        session.add(new)
    previous_account_id = connector.account_id
    # Forked only once every check has passed, so a refused switch never
    # leaves a working copy behind. Inside a checked-out branch the login
    # change lands on the branch's copy and Main keeps its login.
    working = ensure_working_copy(
        session,
        connector,
        resource_kind=AssetKind.CONNECTOR.value,
        display_name=connector.display_name,
        actor_id=actor_id,
    )
    bind_account(working, new)
    # A fresh login gets a fresh start: the last failure belonged to the old one.
    working.status = "active"
    working.consecutive_failures = 0
    working.last_error_kind = None
    session.add(working)
    record_event(
        session=session,
        event_type="connector.account.switched",
        actor=actor,
        target_type="connector",
        target_id=str(logical_id),
        details={
            "project_id": str(working.project_id),
            "connector_type": working.connector_type,
            "from_account_id": str(previous_account_id) if previous_account_id else None,
            "to_account_id": str(new.id),
            "accepted_reduced_access": lost,
            **(audit_details or {}),
        },
        required=True,
    )
    return {
        "connector_id": str(logical_id),
        "account_id": str(new.id),
        "previous_account_id": str(previous_account_id) if previous_account_id else None,
        # What the source can no longer do, when the caller accepted that.
        "accepted_reduced_access": lost,
    }


__all__ = [
    "router",
    "check_login",
    "lost_capabilities",
    "switch_to_login",
    "verify_switch_authority",
]
