"""Sync a login's connections again right after its owner signs it in again."""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session, col, select

from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineDefinition
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.connector_pipelines.repository import (
    connector_sync_steps,
    connectors_synced_by_definition,
)
from backend.modules.managed_pipelines.dispatch.queue import queue_pipeline_advance
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
)
from backend.modules.permissions.tenant_roles import resolve_tenant_capabilities

logger = logging.getLogger(__name__)

#: Starting a pipeline run takes the same authority as the Run button.
RUN_CAPABILITY = "tenant.pipeline.manage"


def may_run_pipelines(session: Session, *, project: Project, actor_id: uuid.UUID) -> bool:
    """Whether the person may start this project's pipelines: what Run requires."""
    authz = resolve_project_authz(session, project.id, actor_id)
    if authz is None or not authz.can("pipeline.read"):
        return False
    user = session.get(User, actor_id)
    if user is not None and user.is_admin:
        return True
    return RUN_CAPABILITY in resolve_tenant_capabilities(
        session, tenant_id=project.tenant_id, user_id=actor_id
    )


def resync_login_connections(
    session: Session, *, account_id: uuid.UUID, project: Project, actor_id: uuid.UUID
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Start one run of each pipeline that syncs the login's working connections in ``project``.

    Each run starts at the steps that sync those connections and carries on
    through everything after them. Returns each started run's id with the
    connections it syncs. A connection no pipeline syncs is left alone: nothing
    creates a pipeline on its own. When the person may not run pipelines, or a
    pipeline refuses to start, its connections sync on their own schedules and
    the sign-in still succeeds. Runs go to the worker when the caller commits.
    """
    if not may_run_pipelines(session, project=project, actor_id=actor_id):
        return {}
    connector_ids = list(
        session.exec(
            select(ConnectorConfig.id).where(
                ConnectorConfig.account_id == account_id,
                ConnectorConfig.project_id == project.id,
                ConnectorConfig.status == "active",
            )
        ).all()
    )
    synced = connectors_synced_by_definition(session, project=project, connector_ids=connector_ids)
    if not synced:
        return {}
    live = set(
        session.exec(
            select(ManagedPipelineDefinition.id).where(
                col(ManagedPipelineDefinition.id).in_(list(synced)),
                col(ManagedPipelineDefinition.archived_at).is_(None),
            )
        ).all()
    )
    started: dict[uuid.UUID, list[uuid.UUID]] = {}
    for definition_id in sorted(live, key=str):
        connectors = sorted(synced[definition_id], key=str)
        run_id = _start_from_sync_steps(
            session,
            project=project,
            definition_id=definition_id,
            connectors=connectors,
            actor_id=actor_id,
            run_key=f"sign-in-again:{account_id}:{definition_id}:{uuid.uuid4()}",
        )
        if run_id is not None:
            started[run_id] = connectors
    return started


def _start_from_sync_steps(
    session: Session,
    *,
    project: Project,
    definition_id: uuid.UUID,
    connectors: list[uuid.UUID],
    actor_id: uuid.UUID,
    run_key: str,
) -> uuid.UUID | None:
    from backend.modules.managed_pipelines import start_pipeline_run

    steps = sorted(
        {
            step
            for connector_id in connectors
            for step in connector_sync_steps(
                session, definition_id=definition_id, connector_id=connector_id
            )
        }
    )
    try:
        # A pipeline that refuses to start must not undo the sign-in itself.
        with session.begin_nested():
            run = start_pipeline_run(
                session,
                project=project,
                definition_id=definition_id,
                actor_id=actor_id,
                trigger_reason="manual",
                run_key=run_key,
                start_node_keys=steps,
                include_downstream=True,
                advance_immediately=False,
            )
    except (
        ManagedPipelineConflictError,
        ManagedPipelineNotFoundError,
        ManagedPipelineValidationError,
    ) as exc:
        logger.warning("Sign-in again left pipeline %s to its own schedule: %s", definition_id, exc)
        return None
    queue_pipeline_advance(session, run)
    return run.id


__all__ = ["may_run_pipelines", "resync_login_connections"]
