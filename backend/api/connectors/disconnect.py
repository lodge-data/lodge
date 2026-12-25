"""Removing one connection: the checks a caller must pass, then the branch-aware delete.

`DELETE /api/connectors/{id}` and deleting a login together with its
connections both go through here, so the two can never disagree about who may
remove a connection.
"""

from __future__ import annotations

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.deps import (
    ProjectPolicyOperation,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.accounts import require_connection_owner
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.assets import AssetKind
from backend.modules.project_branches.copy_on_write import record_working_copy_change


def require_disconnect_allowed(
    session: Session, connector: ConnectorConfig, user: AuthUser
) -> None:
    """Raise unless the caller may remove this connection."""
    verify_project_access(session, connector.project_id, user)
    # This viewer check cannot refuse anyone the verify_project_access
    # above already refused: the gate 404s iff the role is None or
    # outranked, and "viewer" is the lowest rank. Naming the capability
    # keeps the check and the population identical. Whether this route
    # should require WRITE is a separate, open product question.
    verify_project_capability(
        session,
        connector.project_id,
        user,
        "connector.read",
        detail="Connector not found",
    )
    verify_project_irb_active(
        session,
        connector.project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    verify_project_export_controls(
        session,
        connector.project_id,
        user,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    require_connection_owner(session, connector, user.user_id)


def can_disconnect(session: Session, connector: ConnectorConfig, user: AuthUser) -> bool:
    try:
        require_disconnect_allowed(session, connector, user)
    except HTTPException:
        return False
    return True


def disconnect_connection(session: Session, connector: ConnectorConfig, user: AuthUser) -> None:
    """Check the caller may remove the connection, then remove it. Does not commit."""
    require_disconnect_allowed(session, connector, user)
    if current_project_branch_id() is None:
        session.delete(connector)
        return
    # A branch may not physically remove a Main-owned row, and
    # ``connector_configs`` carries no deleted_at/archived_at column to
    # soft-delete into. Record the deletion as a branch change instead:
    # the read overlay hides any Main row a branch change points at, so
    # the connector is gone for the rest of this branch's life, and
    # merge performs the real delete on promotion. A row the branch
    # itself owns is dropped outright once that record exists.
    record_working_copy_change(
        session,
        connector,
        resource_kind=AssetKind.CONNECTOR.value,
        display_name=connector.display_name,
        change_type="deleted",
        actor_id=parse_actor(user),
    )
    if not is_main_owned(connector):
        session.delete(connector)
