"""Current human authority and governed data connections for pipeline runs."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines import (
    ManagedPipelineRun,
    ManagedPipelineRunEventKind,
    ManagedPipelineRunNode,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.permissions.data_access.grant_inputs import persisted_actor
from backend.modules.permissions.data_access.record_admission import (
    UngovernedSession,
    assert_governed,
)


def run_actor(session: Session, project: Project, run: ManagedPipelineRun) -> uuid.UUID:
    """Use the saved initiating person, falling back to the current definition owner."""
    definition = session.execute(
        text(
            "SELECT owner_id FROM managed_pipeline_definitions WHERE id=:id "
            "AND project_id=:project "
            "AND tenant_id IS NOT DISTINCT FROM :tenant"
        ),
        {"id": run.definition_id, "project": project.id, "tenant": project.tenant_id},
    ).one_or_none()
    if definition is None:
        raise ManagedPipelineValidationError("Pipeline definition is unavailable")
    for identifier in dict.fromkeys((run.actor_id, definition.owner_id)):
        if identifier is not None:
            try:
                persisted_actor(session, project.id, identifier)
            except PermissionError:
                continue
            return identifier
    raise ManagedPipelineValidationError("Reassign this pipeline's owner to an active person")


def resolve_run_actor(
    session: Session, project: Project, run: ManagedPipelineRun, now: datetime
) -> uuid.UUID | None:
    """Persist an actionable blocked run when neither saved person nor owner survives."""
    try:
        return run_actor(session, project, run)
    except ManagedPipelineValidationError as exc:
        from backend.modules.managed_pipelines.events.service import (
            emit_node_diff_events,
            emit_run_event,
        )
        from backend.modules.managed_pipelines.runs.state import (
            OPEN_RUN_NODE_STATUSES,
            mark_node_failed,
        )

        nodes = {
            node.node_key: node
            for node in session.exec(
                select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run.id)
            ).all()
        }
        previous = {key: node.status for key, node in nodes.items()}
        for node in nodes.values():
            if node.status in OPEN_RUN_NODE_STATUSES:
                mark_node_failed(
                    node, now=now, message=str(exc), status="blocked", kind="owner_required"
                )
                session.add(node)
        run.status = "blocked"
        run.completed_at = now
        run.terminal_error_summary = str(exc)
        session.add(run)
        emit_node_diff_events(session, run, previous, nodes, now=now)
        emit_run_event(
            session,
            run,
            kind=ManagedPipelineRunEventKind.RUN_BLOCKED.value,
            payload={"terminal_error_summary": str(exc)},
            now=now,
        )
        session.flush()
        return None


@contextmanager
def actor_reader(
    session: Session, project: Project, actor_id: uuid.UUID, *, fresh: bool = False
) -> Iterator[Session]:
    """Read data through runtime RLS, even when the enclosing job uses the system pool."""
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(actor_id))):
        if not fresh:
            try:
                assert_governed(session)
            except UngovernedSession:
                pass
            else:
                yield session
                return
        from backend.workers.runtime import get_session

        with get_session() as reader:
            assert_governed(reader)
            yield reader
