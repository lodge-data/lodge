"""Durable, cancellable preparation of complete network card context."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_owned_by, owned_by_clause
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.projects.projects import Project
from backend.modules.asset_graph import (
    DynamicPartitionsSpec,
    add_partition_key,
    enqueue_asset_execution,
)
from backend.modules.asset_graph.core.registry import asset
from backend.modules.asset_graph.dispatch.execution_lock import (
    execution_dedupe_key,
    lock_execution_dedupe,
)
from backend.modules.asset_graph.dispatch.pending import (
    remember_deferred_trigger,
    remember_pending_trigger,
)
from backend.modules.asset_graph.dispatch.progress import GraphProgress
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionDeadline,
    graph_execution_scope,
)
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.object_storage import project_storage_scope
from backend.modules.ontology.insights.refresh import (
    configured_types,
    pending_query,
    refresh_project,
)
from backend.modules.ontology.insights.scoring import briefed_types

ASSET_KEY = "entity_brief_refresh"
PARTITIONS = DynamicPartitionsSpec(name="entity_brief_projects")
YIELD_RETRY_DELAY = timedelta(minutes=1)
#: How often a finished project is checked for cards its data or time windows
#: have made stale. A check that finds none builds nothing.
CHECK_INTERVAL = timedelta(minutes=10)


def yield_for_foreground(session: Session) -> bool:
    # Import after worker boot; the existing cache refresh owns the host budget.
    from backend.api.ontology.read_cache_refresh import host_busy
    from backend.modules.asset_graph.dispatch.status import RETRY_PRIORITY_ASSETS

    if host_busy(session):
        return True
    return (
        session.exec(
            select(AssetGraphExecution.id)
            .where(col(AssetGraphExecution.asset_key).in_(RETRY_PRIORITY_ASSETS))
            .where(col(AssetGraphExecution.status).in_({"queued", "running"}))
            .where(col(AssetGraphExecution.next_attempt_at) <= datetime.now(timezone.utc))
            .limit(1)
        ).first()
        is not None
    )


def prepare_entity_briefs(*, context: RunContext) -> dict:
    if not settings.read_cache_enabled:
        return {"disabled": True}
    project_id = uuid.UUID(str(context.partition_key))
    project = context.session.get(Project, project_id)
    if project is None:
        raise ValueError("Card refresh project not found")
    execution_id = context.metadata.get("asset_graph_execution_id")
    if execution_id is None:
        raise ValueError("Card refresh requires a durable execution for progress and cancellation")
    deadline = context.deadline or GraphExecutionDeadline.from_now(300, renew_on_progress=True)
    progress = GraphProgress(uuid.UUID(str(execution_id)), deadline=deadline)

    @contextmanager
    def read_session():
        from backend.workers.runtime import get_session

        with get_session() as session:
            session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            session.execute(text("SET TRANSACTION READ ONLY"))
            with graph_execution_scope(session, deadline, progress):
                yield session

    with project_storage_scope(project.tenant_id, project.id):
        result = refresh_project(
            project_id,
            session_factory=read_session,
            check_cancelled=progress.check_cancelled,
            report=progress.report,
            should_yield=yield_for_foreground,
        )
    if not result["complete"] and result["total"] > 0:
        row = context.session.get(
            AssetGraphExecution,
            uuid.UUID(str(execution_id)),
            populate_existing=True,
            with_for_update=True,
        )
        if row is None or (
            row.asset_key != ASSET_KEY
            or row.partition_key != str(project.id)
            or row.tenant_id != project.tenant_id
            or not is_owned_by(row, current_project_branch_id(), session=context.session)
        ):
            raise ValueError("Card continuation execution is outside its project and branch")
        if row.status == AssetGraphExecutionStatus.RUNNING and row.cancel_requested_at is None:
            now = datetime.now(timezone.utc)
            if result["prepared"] == 0:
                remember_deferred_trigger(
                    context.session,
                    row=row,
                    event_emitted_at=now,
                    not_before=now + YIELD_RETRY_DELAY,
                )
            else:
                remember_pending_trigger(row, now)
            context.session.add(row)
    return result


def register_entity_brief_refresh_asset() -> None:
    asset(
        key=ASSET_KEY,
        group="network",
        partitions=PARTITIONS,
        description="Prepare complete network cards from the latest completed refresh.",
        # Cards commit batch by batch and a pass builds only cards that are
        # missing or stale, so a restarted pass skips every card already built.
        resumable=True,
    )(prepare_entity_briefs)


def enqueue_due_brief_refreshes(session: Session) -> int:
    """Continue bounded passes, and check finished projects for stale cards."""
    if not settings.read_cache_enabled:
        return 0
    now = datetime.now(timezone.utc)
    queued = 0
    projects = {
        (row.project_id, row.tenant_id) for row in briefed_types(session, recording_only=False)
    }
    for project_id, tenant_id in sorted(projects, key=lambda value: str(value[0])):
        lock_execution_dedupe(session, execution_dedupe_key(ASSET_KEY, str(project_id), tenant_id))
        row = session.exec(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.asset_key) == ASSET_KEY)
            .where(col(AssetGraphExecution.partition_key) == str(project_id))
            .where(col(AssetGraphExecution.tenant_id) == tenant_id)
            .where(owned_by_clause(AssetGraphExecution, current_project_branch_id()))
            .with_for_update()
        ).one_or_none()
        continuing = (
            row is not None
            and row.stage == "cards_pending"
            and row.status == AssetGraphExecutionStatus.SUCCEEDED
        )
        if row is not None:
            if row.status in {AssetGraphExecutionStatus.RUNNING, AssetGraphExecutionStatus.QUEUED}:
                continue
            interval = timedelta(minutes=1) if continuing else CHECK_INTERVAL
            finished = row.last_finished_at or row.updated_at
            if row.status == AssetGraphExecutionStatus.CANCELLED:
                finished = row.cancel_requested_at or finished
            if finished is not None:
                finished = (
                    finished.replace(tzinfo=timezone.utc) if finished.tzinfo is None else finished
                )
                if now - finished < interval and not (
                    row.status == AssetGraphExecutionStatus.SUCCEEDED
                    and row.stage == "cards_ready"
                    and _has_unprepared_cards(session, project_id, tenant_id)
                ):
                    continue
        add_partition_key(session, PARTITIONS, str(project_id))
        enqueue_asset_execution(
            session,
            ASSET_KEY,
            partition_key=str(project_id),
            tenant_id=tenant_id,
            source="scheduled",
            now=now,
        )
        queued += 1
        if queued >= settings.read_cache_refresh_projects_per_tick:
            break
    return queued


def _has_unprepared_cards(
    session: Session, project_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> bool:
    project = session.get(Project, project_id)
    if project is None or project.tenant_id != tenant_id:
        return False
    return any(
        session.exec(select(pending_query(project, configured, freshness=None).exists())).one()
        for configured in configured_types(session, project)
    )


register_entity_brief_refresh_asset()
