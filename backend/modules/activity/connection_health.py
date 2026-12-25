"""Connection health with the same account audience as the Connections page."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.orm import load_only as sqlalchemy_load_only
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.core.connectors.security.accounts import require_connection_visible
from backend.core.ontology.branch_scope import branch_scope_clause, exact_branch_scope_clause
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import CONNECTOR_SYNC_JOB_TYPE, IngestionJob
from backend.models.projects.projects import Project

# SQLModel exposes mapped attributes as their value type to static checkers.
load_columns = cast(Any, sqlalchemy_load_only)


@dataclass(frozen=True)
class ConnectionHealthItem:
    id: uuid.UUID
    name: str
    status: str
    last_sync_at: datetime | None
    last_success_at: datetime | None
    last_error_at: datetime | None
    consecutive_failures: int
    latest_sync_status: str | None
    latest_sync_failed_items: int


def visible_connections(
    session: Session, project: Project, user: AuthUser
) -> list[ConnectorConfig]:
    """Use the same account-audience gate as the connections directory."""
    rows = list(
        session.exec(
            select(ConnectorConfig)
            .options(
                load_columns(
                    ConnectorConfig.id,
                    ConnectorConfig.project_id,
                    ConnectorConfig.tenant_id,
                    ConnectorConfig.account_id,
                    ConnectorConfig.connector_type,
                    ConnectorConfig.display_name,
                    ConnectorConfig.status,
                    ConnectorConfig.last_sync_at,
                    ConnectorConfig.last_error_at,
                    ConnectorConfig.last_error_kind,
                    ConnectorConfig.consecutive_failures,
                )
            )
            .where(
                col(ConnectorConfig.project_id) == project.id,
                col(ConnectorConfig.tenant_id) == project.tenant_id,
                branch_scope_clause(ConnectorConfig),
            )
        ).all()
    )
    account_ids = {row.account_id for row in rows if row.account_id is not None}
    # Keep the objects alive in the identity map so the existing grant helper
    # does not issue a query for each connection.
    accounts = (
        list(
            session.exec(
                select(ConnectorAccount)
                .options(
                    load_columns(
                        ConnectorAccount.id,
                        ConnectorAccount.tenant_id,
                        ConnectorAccount.connector_type,
                        ConnectorAccount.audience,
                        ConnectorAccount.owner_user_id,
                        ConnectorAccount.project_ids,
                    )
                )
                .where(col(ConnectorAccount.id).in_(account_ids))
            ).all()
        )
        if account_ids
        else []
    )
    visible: list[ConnectorConfig] = []
    for row in rows:
        try:
            require_connection_visible(session, row, actor_id=user.user_id)
        except HTTPException as exc:
            if exc.status_code not in (403, 404):
                raise
            continue
        visible.append(row)
    _ = accounts
    return visible


def connection_health(
    session: Session, project: Project, user: AuthUser
) -> list[ConnectionHealthItem]:
    connections = visible_connections(session, project, user)
    ids = [row.id for row in connections]
    if not ids:
        return []
    statement = (
        sa.select(col(IngestionJob.connector_id), sa.func.max(col(IngestionJob.completed_at)))
        .where(
            col(IngestionJob.project_id) == project.id,
            col(IngestionJob.tenant_id) == project.tenant_id,
        )
        .where(col(IngestionJob.connector_id).in_(ids))
        .where(col(IngestionJob.job_type) == CONNECTOR_SYNC_JOB_TYPE)
        .where(col(IngestionJob.status).in_(("complete", "completed", "succeeded")))
        .where(col(IngestionJob.failed_files) == 0)
        .where(exact_branch_scope_clause(IngestionJob))
        .group_by(col(IngestionJob.connector_id))
    )
    successes: dict[uuid.UUID, datetime | None] = {
        connector_id: completed_at
        for connector_id, completed_at in session.execute(statement).all()
        if connector_id is not None
    }
    latest_rows = (
        sa.select(
            col(IngestionJob.connector_id),
            col(IngestionJob.status),
            col(IngestionJob.failed_files),
            sa.func.row_number()
            .over(
                partition_by=col(IngestionJob.connector_id),
                order_by=(col(IngestionJob.created_at).desc(), col(IngestionJob.id).desc()),
            )
            .label("position"),
        )
        .where(
            col(IngestionJob.project_id) == project.id,
            col(IngestionJob.tenant_id) == project.tenant_id,
            col(IngestionJob.connector_id).in_(ids),
            col(IngestionJob.job_type) == CONNECTOR_SYNC_JOB_TYPE,
            exact_branch_scope_clause(IngestionJob),
        )
        .subquery()
    )
    latest = {
        row.connector_id: (row.status, row.failed_files)
        for row in session.execute(sa.select(latest_rows).where(latest_rows.c.position == 1))
    }
    return [
        ConnectionHealthItem(
            id=row.id,
            name=row.display_name or row.connector_type.replace("_", " "),
            status=row.status,
            last_sync_at=row.last_sync_at,
            last_success_at=successes.get(row.id),
            last_error_at=row.last_error_at,
            consecutive_failures=row.consecutive_failures,
            latest_sync_status=latest.get(row.id, (None, 0))[0],
            latest_sync_failed_items=latest.get(row.id, (None, 0))[1],
        )
        for row in sorted(
            connections, key=lambda row: ((row.display_name or "").casefold(), str(row.id))
        )
    ]
