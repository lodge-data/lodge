"""Where a login is used: its connections, their projects, and the pipelines syncing them.

A connection counts as visible when the caller passes the read checks of its
project and `require_connection_visible`, the same checks
`GET /api/connectors/{id}` applies. Connections the caller cannot see are only
counted, never named. Row-level security can also hide connections from the
request's own session, and no request may count across it, so `hidden` counts
only the ones this session can read: `None` means none are known, not that
none exist. Deleting the login still refuses on the foreign key when a
connection hidden that way uses it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.api.connectors.disconnect import can_disconnect
from backend.api.deps import (
    ProjectPolicyOperation,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.accounts import require_connection_visible
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.connector_pipelines.repository import syncs_connector
from backend.modules.permissions.data_access.record_admission import visible_ids


@dataclass(frozen=True)
class LoginUses:
    """The connections using a login that the caller can see, and how many it cannot."""

    connections: list[ConnectorConfig]
    views: list[dict[str, Any]]
    hidden: int | None


def _passes(check: Callable[[], object]) -> bool:
    try:
        check()
    except HTTPException:
        return False
    return True


def _project_readable(session: Session, project_id: uuid.UUID, user: AuthUser) -> bool:
    """The checks `GET /api/connectors/{id}` applies to the connection's project."""
    try:
        verify_project_capability(
            session, project_id, user, "connector.read", detail="Connector not found"
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
    except HTTPException:
        return False
    return True


def _pipelines_by_connection(
    session: Session, connections: list[ConnectorConfig], user: AuthUser
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """Non-archived Main pipelines with an enabled sync step for each connection,
    limited to those the caller can read. One statement finds them all."""
    if not connections:
        return {}
    rows = session.exec(
        select(
            ManagedPipelineDefinition.id,
            ManagedPipelineDefinition.name,
            ManagedPipelineDefinition.project_id,
            ConnectorConfig.id,
        )
        .where(col(ConnectorConfig.id).in_([connection.id for connection in connections]))
        .where(ManagedPipelineDefinition.project_id == ConnectorConfig.project_id)
        .where(main_owned_clause(ManagedPipelineDefinition))
        .where(col(ManagedPipelineDefinition.archived_at).is_(None))
        .where(syncs_connector(col(ManagedPipelineDefinition.id), col(ConnectorConfig.id)))
        .order_by(col(ManagedPipelineDefinition.name))
        # Main definitions only, whichever branch the caller has selected.
        .execution_options(include_all_project_branches=True)
    ).all()
    readable: set[uuid.UUID] = set()
    for project_id in {project_id for _, _, project_id, _ in rows}:
        if _passes(lambda: verify_project_capability(session, project_id, user, "pipeline.read")):
            readable |= visible_ids(
                session,
                project_id,
                AssetKind.WORKFLOW_AUTOMATION,
                [pipeline_id for pipeline_id, _, owner, _ in rows if owner == project_id],
            )
    found: dict[uuid.UUID, list[dict[str, str]]] = {}
    for pipeline_id, name, _, connection_id in rows:
        if pipeline_id in readable:
            found.setdefault(connection_id, []).append({"id": str(pipeline_id), "name": name})
    return found


def _project_names(session: Session, project_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    ids = list(set(project_ids))
    if not ids:
        return {}
    return dict(
        session.exec(select(Project.id, Project.name).where(col(Project.id).in_(ids))).all()
    )


def login_uses(session: Session, account_id: uuid.UUID, user: AuthUser) -> LoginUses:
    """The connections using the login, as the caller may see them."""
    rows = list(
        session.exec(
            select(ConnectorConfig)
            .where(ConnectorConfig.account_id == account_id)
            .order_by(col(ConnectorConfig.display_name), col(ConnectorConfig.id))
        ).all()
    )
    visible = _visible_rows(session, rows, user)
    names = _project_names(session, (row.project_id for row in visible))
    pipelines = _pipelines_by_connection(session, visible, user)
    # Every check `can_disconnect` runs depends on the project and on the
    # login's owner, which all these connections share: one answer per project.
    removable: dict[uuid.UUID, bool] = {}
    for row in visible:
        if row.project_id not in removable:
            removable[row.project_id] = can_disconnect(session, row, user)
    views = [
        {
            "id": str(row.id),
            "name": row.display_name,
            "project_id": str(row.project_id),
            "project_name": names.get(row.project_id, ""),
            "pipelines": pipelines.get(row.id, []),
            "can_remove": removable[row.project_id],
        }
        for row in visible
    ]
    hidden = len(rows) - len(visible)
    return LoginUses(connections=visible, views=views, hidden=hidden or None)


def _visible_rows(
    session: Session, rows: list[ConnectorConfig], user: AuthUser
) -> list[ConnectorConfig]:
    """The rows the caller may see. Project checks run once per distinct project."""
    readable = {
        project_id
        for project_id in {row.project_id for row in rows}
        if _project_readable(session, project_id, user)
    }
    return [
        row
        for row in rows
        if row.project_id in readable and _connection_visible(session, row, user)
    ]


def _connection_visible(session: Session, row: ConnectorConfig, user: AuthUser) -> bool:
    try:
        require_connection_visible(session, row, actor_id=user.user_id)
    except HTTPException:
        return False
    return True


def used_elsewhere(
    session: Session, account_ids: list[uuid.UUID], project: Project, user: AuthUser
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """Per login, the connections the caller can see in other projects, from one statement."""
    if not account_ids:
        return {}
    rows = list(
        session.exec(
            select(ConnectorConfig)
            .where(col(ConnectorConfig.account_id).in_(account_ids))
            .where(ConnectorConfig.tenant_id == project.tenant_id)
            .where(ConnectorConfig.project_id != project.id)
            .order_by(col(ConnectorConfig.display_name), col(ConnectorConfig.id))
        ).all()
    )
    visible = _visible_rows(session, rows, user)
    names = _project_names(session, (row.project_id for row in visible))
    found: dict[uuid.UUID, list[dict[str, str]]] = {}
    for row in sorted(visible, key=lambda item: names.get(item.project_id, "")):
        if row.account_id is not None:
            found.setdefault(row.account_id, []).append(
                {"name": row.display_name, "project_name": names.get(row.project_id, "")}
            )
    return found
