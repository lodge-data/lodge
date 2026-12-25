"""Starting use cases for self-serve signup: copy a template, its app and its data.

A use case is a Lodge-owned template project named in
``settings.self_serve_use_case_templates`` (use-case key -> project id). Choosing
one at signup copies the template into the new organization's first project
through the normal services. The definition: entity and relationship types,
functions, agent tasks, tables, tabular mappings, pipelines with their
triggers, operation types and apps. The data a person put into the template:
uploaded files, documents and table rows, hand-asserted records and links with
their dated values and document citations, map overlays and Library folders.
A table a connector fills is copied frozen, with the rows the connector last
wrote; the connector is not copied, so its sync steps and triggers are left
out of the copied pipelines. What a copied pipeline or mapping produces is not
copied: the copy's first run produces it again in the new organization.

Every id the template's JSON or app source names is remapped to the copy. An id
that is neither part of the copy nor the template project itself refuses the
whole copy, so a copied organization never points into another tenant.
Connectors, credentials, secrets and tenant settings are never read for
copying.

Each copied pipeline is paused (``triggers_enabled=False``) and runs once. A
pipeline with an AI step, and the search vectors of copied documents, wait
until funded or customer AI is connected
(``start_ai_pipelines_when_ready``).

This module knows no particular use case. Scenario facts live in the template
project's data.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.self_serve_signups import SelfServeSignup
from backend.models.operations.project_deletions import ProjectDeletion
from backend.models.pipelines import (
    ManagedPipelineRun,
)
from backend.models.pipelines.enums import ManagedPipelineTriggerType
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.dispatch.queue import queue_pipeline_advance
from backend.modules.managed_pipelines.runs.execution_entrypoints import start_pipeline_run
from backend.modules.metering.ai_funding import funding_policy
from backend.modules.metering.customer_ai_setup import ai_setup_complete
from backend.modules.projects.data_copy.embedding import (
    documents_awaiting_embedding,
    queue_document_embedding,
)
from backend.modules.projects.definition_copy import (
    DefinitionCopyError,
    copy_project_definition,
    report_from_markers,
)
from backend.modules.projects.definition_copy.report import CopyReport
from backend.modules.tenants.self_serve import SelfServeSignupError

logger = logging.getLogger(__name__)

STATUS_PENDING = "pending"
STATUS_APPLYING = "applying"
STATUS_APPLIED = "applied"
STATUS_AWAITING_AI = "awaiting_ai"
STATUS_FAILED = "failed"

_UNOFFERED = "Choose one of the offered starting use cases."
#: Rows copied per scheduled run. A copy is a few hundred statements.
_BATCH_SIZE = 3
#: Organizations checked for a connected AI per sweep, least recently checked first.
_AI_SWEEP_BATCH = 50
#: A row claimed this long ago whose copy never finished is claimed again.
_STALE_CLAIM = timedelta(hours=1)
_FIRST_RUN_SERVICE = "self_serve_use_case"
_FIRST_RUN_KEY = "use_case_first_run"


# ---------------------------------------------------------------------------
# Signup-facing helpers
# ---------------------------------------------------------------------------


def list_use_cases(session: Session) -> list[dict[str, str]]:
    """Every configured use case whose template project is available, sorted by name."""
    offered: list[dict[str, str]] = []
    with tenant_scope(None):
        for key, project_id in settings.self_serve_use_case_templates.items():
            project = _available_template(session, project_id)
            if project is None:
                continue
            offered.append(
                {"key": key, "name": project.name, "description": project.description or ""}
            )
    return sorted(offered, key=lambda item: (item["name"].lower(), item["key"]))


def validate_use_case_choice(session: Session, key: str | None) -> str | None:
    """The chosen key when it is offered, None when nothing was chosen."""
    if key is None or not key.strip():
        return None
    chosen = key.strip()
    if chosen not in {item["key"] for item in list_use_cases(session)}:
        raise SelfServeSignupError(_UNOFFERED)
    return chosen


def queue_starting_use_case(session: Session, row: SelfServeSignup) -> None:
    """Queue the chosen use case for copying once the organization exists. Does not commit."""
    if not row.starting_use_case:
        return
    _set_status(session, row, STATUS_PENDING)


def _available_template(session: Session, project_id: uuid.UUID) -> Project | None:
    project = session.get(Project, project_id)
    if project is None:
        return None
    deleting = session.exec(
        select(ProjectDeletion.id)
        .where(ProjectDeletion.target_project_id == project_id)
        .where(col(ProjectDeletion.status).not_in(["failed", "cancelled"]))
        .limit(1)
    ).first()
    return None if deleting is not None else project


# ---------------------------------------------------------------------------
# AI connection
# ---------------------------------------------------------------------------


def organization_ai_connected(session: Session, tenant_id: uuid.UUID) -> bool:
    """A credit grant supplies both routes without customer credentials."""
    with tenant_scope(tenant_id):
        policy = funding_policy(session, tenant_id)
        if policy and policy.agent_model:
            from backend.core.llm.dispatch import has_active_agent, has_active_embedder

            return has_active_agent(session) and has_active_embedder(session)
        return ai_setup_complete(session, tenant_id)


# ---------------------------------------------------------------------------
# Scheduled handlers
# ---------------------------------------------------------------------------


def apply_pending_use_cases(session: Session) -> dict[str, int]:
    """Copy each claimed signup's use case into its organization. Scheduled task handler."""
    counts = {"claimed": 0, "applied": 0, "awaiting_ai": 0, "failed": 0, "skipped": 0}
    row_ids = _claim_pending_rows(session)
    counts["claimed"] = len(row_ids)
    for row_id in row_ids:
        outcome = _apply_claimed_row(session, row_id)
        counts[outcome] += 1
    return counts


def start_ai_pipelines_when_ready(session: Session) -> dict[str, int]:
    """Start copied AI pipelines and embed copied documents once their organization connects AI.

    Scheduled task handler. Each call checks the ``_AI_SWEEP_BATCH`` signups
    checked longest ago; a signup still waiting moves to the back of the line.
    The first run's fixed ``run_key`` makes a second start impossible.
    """
    counts = {"checked": 0, "started_runs": 0, "applied": 0, "waiting": 0, "failed": 0}
    with tenant_scope(None):
        row_ids = list(
            session.exec(
                select(SelfServeSignup.id)
                .where(SelfServeSignup.starting_use_case_status == STATUS_AWAITING_AI)
                .order_by(col(SelfServeSignup.updated_at))
                .limit(_AI_SWEEP_BATCH)
            ).all()
        )
    session.rollback()
    for row_id in row_ids:
        counts["checked"] += 1
        outcome, started = _start_ai_runs_for_row(session, row_id)
        counts["started_runs"] += started
        counts[outcome] += 1
    return counts


def _claim_pending_rows(session: Session) -> list[uuid.UUID]:
    now = datetime.now(timezone.utc)
    with tenant_scope(None):
        rows = list(
            session.exec(
                select(SelfServeSignup)
                .where(
                    or_(
                        col(SelfServeSignup.starting_use_case_status) == STATUS_PENDING,
                        and_(
                            col(SelfServeSignup.starting_use_case_status) == STATUS_APPLYING,
                            col(SelfServeSignup.updated_at) < now - _STALE_CLAIM,
                        ),
                    )
                )
                .order_by(col(SelfServeSignup.updated_at))
                .limit(_BATCH_SIZE)
                .with_for_update(skip_locked=True)
            ).all()
        )
        for row in rows:
            if row.starting_use_case_status == STATUS_APPLYING:
                logger.warning("Reclaiming starting use case copy for signup %s", row.id)
            _set_status(session, row, STATUS_APPLYING)
        session.commit()
    return [row.id for row in rows]


def _lock_row(session: Session, row_id: uuid.UUID, status: str) -> SelfServeSignup | None:
    """Lock one row in ``status``; None when another worker holds it or it moved on."""
    with tenant_scope(None):
        return session.exec(
            select(SelfServeSignup)
            .where(SelfServeSignup.id == row_id)
            .where(SelfServeSignup.starting_use_case_status == status)
            .with_for_update(skip_locked=True)
        ).first()


def _apply_claimed_row(session: Session, row_id: uuid.UUID) -> str:
    # The row stays locked for the whole copy, so a reclaim skips it while it runs.
    row = _lock_row(session, row_id, STATUS_APPLYING)
    if row is None:
        session.rollback()
        return "skipped"
    tenant_id = row.tenant_id
    try:
        with tenant_scope(tenant_id), selected_branch_scope(None):
            status = _copy_and_start(session, row)
            _set_status(session, row, status)
            session.flush()
        session.commit()
    except Exception as exc:
        session.rollback()
        logger.exception(
            "Starting use case %r failed for signup %s (tenant %s)",
            row.starting_use_case,
            row_id,
            tenant_id,
        )
        _mark_failed(session, row_id, STATUS_APPLYING, _readable_error(exc))
        return "failed"
    return "awaiting_ai" if status == STATUS_AWAITING_AI else "applied"


def _start_ai_runs_for_row(session: Session, row_id: uuid.UUID) -> tuple[str, int]:
    row = _lock_row(session, row_id, STATUS_AWAITING_AI)
    if row is None:
        session.rollback()
        return "waiting", 0
    tenant_id = row.tenant_id
    try:
        if tenant_id is None or not organization_ai_connected(session, tenant_id):
            # Back of the line, so organizations that never connect AI cannot starve others.
            row.updated_at = datetime.now(timezone.utc)
            session.add(row)
            session.commit()
            return "waiting", 0
        with tenant_scope(tenant_id), selected_branch_scope(None):
            project = _target_project(session, row)
            report = report_from_markers(session, project)
            started = _start_ai_work(session, project=project, report=report, actor_id=row.user_id)
            _set_status(session, row, STATUS_APPLIED)
            session.flush()
        session.commit()
    except Exception as exc:
        session.rollback()
        logger.exception(
            "Starting AI pipelines failed for signup %s (tenant %s)", row_id, tenant_id
        )
        _mark_failed(session, row_id, STATUS_AWAITING_AI, _readable_error(exc))
        return "failed", 0
    return "applied", started


def _mark_failed(session: Session, row_id: uuid.UUID, expected: str, message: str) -> None:
    row = _lock_row(session, row_id, expected)
    if row is None:
        session.rollback()
        return
    _set_status(session, row, STATUS_FAILED, error=message)
    session.commit()


def _set_status(
    session: Session, row: SelfServeSignup, status: str, *, error: str | None = None
) -> None:
    row.starting_use_case_status = status
    row.starting_use_case_error = error
    row.updated_at = datetime.now(timezone.utc)
    session.add(row)


def _readable_error(exc: Exception) -> str:
    if isinstance(exc, DefinitionCopyError):
        return str(exc)
    detail = str(exc).strip() or type(exc).__name__
    return f"The starting use case could not be set up: {detail}"


def _target_project(session: Session, row: SelfServeSignup) -> Project:
    if row.tenant_id is None or row.project_id is None or row.user_id is None:
        raise DefinitionCopyError("The organization for this signup does not exist yet.")
    project = session.get(Project, row.project_id)
    if project is None or project.tenant_id != row.tenant_id:
        raise DefinitionCopyError("The organization's first project no longer exists.")
    return project


def _copy_and_start(session: Session, row: SelfServeSignup) -> str:
    key = row.starting_use_case or ""
    source_id = settings.self_serve_use_case_templates.get(key)
    with tenant_scope(None):
        source = _available_template(session, source_id) if source_id is not None else None
    if source is None:
        raise DefinitionCopyError(f"The starting use case {key!r} is no longer offered.")
    project = _target_project(session, row)
    actor_id = row.user_id
    # A project that already holds the copy gets its report back, not a second copy.
    report = copy_project_definition(
        session,
        source_project_id=source.id,
        target_project=project,
        actor_id=actor_id,
        with_data=True,
    )
    _start_first_runs(
        session, project=project, definition_ids=report.non_ai_pipeline_ids, actor_id=actor_id
    )
    if not report.ai_pipeline_ids and not documents_awaiting_embedding(session, project.id):
        return STATUS_APPLIED
    if project.tenant_id is not None and organization_ai_connected(session, project.tenant_id):
        _start_ai_work(session, project=project, report=report, actor_id=actor_id)
        return STATUS_APPLIED
    return STATUS_AWAITING_AI


def _start_ai_work(
    session: Session, *, project: Project, report: CopyReport, actor_id: uuid.UUID | None
) -> int:
    """Start the copied AI pipelines and embed the copied documents.

    The documents are read from the project, not the report: a requeued signup
    gets the first copy's report back, which created nothing this time.
    """
    started = _start_first_runs(
        session, project=project, definition_ids=report.ai_pipeline_ids, actor_id=actor_id
    )
    queue_document_embedding(
        session,
        document_ids=documents_awaiting_embedding(session, project.id),
        tenant_id=project.tenant_id,
    )
    return started


# ---------------------------------------------------------------------------
# First runs and copy markers
# ---------------------------------------------------------------------------


def _start_first_runs(
    session: Session,
    *,
    project: Project,
    definition_ids: Iterable[uuid.UUID],
    actor_id: uuid.UUID | None,
) -> int:
    """Start each pipeline's one-time first run; a pipeline that already has it is skipped."""
    started = 0
    for definition_id in definition_ids:
        run_key = f"{definition_id}:{_FIRST_RUN_KEY}"
        existing = session.exec(
            select(ManagedPipelineRun.id)
            .where(ManagedPipelineRun.project_id == project.id)
            .where(ManagedPipelineRun.run_key == run_key)
        ).first()
        if existing is not None:
            continue
        run = start_pipeline_run(
            session,
            project=project,
            definition_id=definition_id,
            trigger_reason=ManagedPipelineTriggerType.MANUAL.value,
            actor_id=actor_id,
            service_identity=_FIRST_RUN_SERVICE,
            run_key=run_key,
            advance_immediately=False,
        )
        # Offered to the worker after commit; the run sweep recovers a lost offer.
        queue_pipeline_advance(session, run, actor_id=actor_id)
        started += 1
    return started


__all__ = [
    "apply_pending_use_cases",
    "list_use_cases",
    "organization_ai_connected",
    "queue_starting_use_case",
    "start_ai_pipelines_when_ready",
    "validate_use_case_choice",
]
