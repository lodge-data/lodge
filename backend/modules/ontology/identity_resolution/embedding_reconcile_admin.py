"""Queue, report, cancel, and execute project entity-embedding reconciles.

One code path for the admin REST route and the Ontology Studio control tool, in
the same spirit as ``contract_admin``: whichever surface an operator or an agent
comes through, a reconcile is created, described, and cancelled identically.

Why a job rather than a request: the ANN candidate lane blocks on
``entity_embeddings``, and embedding a project's entities takes minutes to hours
on a real corpus. The API enqueues, the worker executes,
:func:`execute_embedding_reconcile` streams progress through short side sessions
so a poller sees movement, and it checks the persisted cancel flag between
embedding batches.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ops._text_redact import redact_text
from backend.models.base import utcnow
from backend.models.knowledge.entity_embedding_reconcile import (
    EMBEDDING_RECONCILE_CANCELLED,
    EMBEDDING_RECONCILE_FAILED,
    EMBEDDING_RECONCILE_QUEUED,
    EMBEDDING_RECONCILE_RUNNING,
    EMBEDDING_RECONCILE_SUCCEEDED,
    EMBEDDING_RECONCILE_TERMINAL_STATUSES,
    EntityEmbeddingReconcileRun,
)
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
    contract_requester_authority,
    uses_model_asset,
)
from backend.modules.ontology.identity_resolution.runs.run_failures import (
    strip_sql_context,
)

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]


class EmbeddingReconcileConflictError(RuntimeError):
    """The requested reconcile cannot exist alongside the current state."""


class EmbeddingReconcileCancelled(RuntimeError):
    """Raised inside the worker when the operator asked the job to stop."""


def active_embedding_reconcile(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> EntityEmbeddingReconcileRun | None:
    """The project's queued or running reconcile, if one exists."""

    stmt = (
        select(EntityEmbeddingReconcileRun)
        .where(col(EntityEmbeddingReconcileRun.project_id) == project_id)
        .where(
            col(EntityEmbeddingReconcileRun.status).in_(
                (EMBEDDING_RECONCILE_QUEUED, EMBEDDING_RECONCILE_RUNNING)
            )
        )
        .order_by(col(EntityEmbeddingReconcileRun.created_at).desc())
        .limit(1)
    )
    stmt = _tenant_filtered(stmt, tenant_id)
    return session.exec(stmt).first()


def create_queued_embedding_reconcile(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None = None,
) -> EntityEmbeddingReconcileRun:
    """Persist a queued reconcile for the project. Caller commits and enqueues.

    A second reconcile alongside a live one would embed the same entities twice
    and race its own writes, so the live job is the answer instead: this raises
    :class:`EmbeddingReconcileConflictError` naming the run already in flight.
    """

    from backend.core.ontology.branch_scope import current_project_branch_id

    contracts = session.exec(
        select(EntityResolutionContract).where(
            EntityResolutionContract.project_id == project_id,
            col(EntityResolutionContract.enabled).is_(True),
        )
    ).all()
    by_contract = {
        str(contract.id): contract_requester_authority(session, contract, actor_id=actor_id)
        for contract in contracts
        if uses_model_asset(contract.splink_blocking_config or {})
    }
    authority = {MODEL_REQUESTER_KEY: by_contract} if by_contract else {}
    existing = active_embedding_reconcile(session, tenant_id=tenant_id, project_id=project_id)
    if existing is not None:
        raise EmbeddingReconcileConflictError(
            f"embedding reconcile {existing.id} is already {existing.status} for this project"
        )
    run = EntityEmbeddingReconcileRun(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=current_project_branch_id(),
        created_by=actor_id,
        status=EMBEDDING_RECONCILE_QUEUED,
        progress={
            **authority,
            "stage": "queued",
            "contracts_completed": 0,
            "detail": "Waiting for an embedding worker.",
        },
    )
    session.add(run)
    return run


def request_embedding_reconcile_cancel(
    session: Session,
    *,
    run: EntityEmbeddingReconcileRun,
) -> EntityEmbeddingReconcileRun:
    """Stop a queued or running reconcile.

    A queued run flips straight to ``cancelled``; the worker's claim refuses to
    start it. A running run keeps its status and gets ``cancel_requested_at``,
    which the worker observes at its next batch or object-type boundary and then
    persists the terminal ``cancelled`` state itself. Repeating the cancel on a
    run already asked to stop is an idempotent no-op.
    """

    if run.status in EMBEDDING_RECONCILE_TERMINAL_STATUSES:
        raise EmbeddingReconcileConflictError(
            f"embedding reconcile is {run.status} and cannot be cancelled"
        )
    run.cancel_requested_at = run.cancel_requested_at or utcnow()
    if run.status == EMBEDDING_RECONCILE_QUEUED:
        run.status = EMBEDDING_RECONCILE_CANCELLED
        run.completed_at = utcnow()
        run.progress = {
            **dict(run.progress or {}),
            "stage": "cancelled",
            "detail": "Cancelled before any embedding started.",
        }
    session.add(run)
    return run


def embedding_reconcile_payload(run: EntityEmbeddingReconcileRun) -> dict[str, Any]:
    """The operator-facing shape both the REST route and the agent return."""

    return {
        "id": str(run.id),
        "project_id": str(run.project_id),
        "status": run.status,
        "progress": {
            key: value for key, value in (run.progress or {}).items() if key != MODEL_REQUESTER_KEY
        },
        "results": dict(run.results or {}),
        "error": run.error,
        "cancel_requested": run.cancel_requested_at is not None,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
    }


def execute_embedding_reconcile(
    *,
    run_id: uuid.UUID,
    session_factory: SessionFactory,
) -> None:
    """Run one queued reconcile to a terminal state inside the worker.

    Every status/progress write uses its own short session so a poller sees
    movement while the embedding session's transaction is still open, and so a
    crash mid-embed still leaves the last committed progress behind.
    """

    claimed = _claim(run_id, session_factory)
    if claimed is None:
        return
    project_id, tenant_id, actor_id, requester_authority = claimed
    completed = 0

    def checkpoint() -> None:
        if _cancel_requested(run_id, session_factory):
            raise EmbeddingReconcileCancelled()

    def on_contract_start(entity_type_name: str, index: int, total: int) -> None:
        checkpoint()
        _write(
            run_id,
            session_factory,
            progress={
                "stage": "embedding",
                "entity_type": entity_type_name,
                "contracts_completed": index,
                "contracts_total": total,
                "detail": (
                    f"Embedding {entity_type_name} objects "
                    f"({index + 1} of {total} configured object types)."
                ),
            },
        )

    def on_contract_complete(entity_type_name: str, stats: dict[str, int] | None) -> None:
        nonlocal completed
        completed += 1
        if stats is None:
            return
        _merge_result(run_id, session_factory, entity_type_name=entity_type_name, stats=stats)

    from backend.modules.ontology.identity_resolution.candidates.embedding_reconciliation import (
        reconcile_project_entity_embeddings,
    )

    try:
        with session_factory() as session:
            reconcile_project_entity_embeddings(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                actor_id=actor_id,
                requester_authority=requester_authority,
                batch_checkpoint=checkpoint,
                on_contract_start=on_contract_start,
                on_contract_complete=on_contract_complete,
            )
            session.commit()
    except EmbeddingReconcileCancelled:
        _write(
            run_id,
            session_factory,
            status=EMBEDDING_RECONCILE_CANCELLED,
            completed_at=utcnow(),
            progress={
                "stage": "cancelled",
                "contracts_completed": completed,
                "detail": f"Cancelled after {completed} object type(s).",
            },
        )
        return
    except Exception as exc:
        logger.exception("entity embedding reconcile %s failed", run_id)
        _write(
            run_id,
            session_factory,
            status=EMBEDDING_RECONCILE_FAILED,
            completed_at=utcnow(),
            # Persisted on the run row and returned verbatim by both HTTP
            # routes and the agent tool, so it gets the same treatment as a
            # resolution run's error_text: provider failures routinely echo
            # the base URL, a partial credential, or the failing statement.
            # ``logger.exception`` above keeps the unredacted text in app logs.
            error=redact_text(strip_sql_context(str(exc))),
            progress={
                "stage": "failed",
                "contracts_completed": completed,
                "detail": f"Failed after {completed} object type(s).",
            },
        )
        raise
    _write(
        run_id,
        session_factory,
        status=EMBEDDING_RECONCILE_SUCCEEDED,
        completed_at=utcnow(),
        progress={
            "stage": "succeeded",
            "contracts_completed": completed,
            "contracts_total": completed,
            "detail": f"Embeddings are current for {completed} configured object type(s).",
        },
    )


def _claim(
    run_id: uuid.UUID,
    session_factory: SessionFactory,
) -> tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None, dict | None] | None:
    """Flip queued -> running under a row lock, or decline the message."""

    with session_factory() as session:
        run = session.get(EntityEmbeddingReconcileRun, run_id, with_for_update=True)
        if run is None:
            logger.warning("entity embedding reconcile %s no longer exists", run_id)
            return None
        if run.status in EMBEDDING_RECONCILE_TERMINAL_STATUSES:
            return None
        if run.cancel_requested_at is not None:
            run.status = EMBEDDING_RECONCILE_CANCELLED
            run.completed_at = utcnow()
            run.progress = {
                **dict(run.progress or {}),
                "stage": "cancelled",
                "detail": "Cancelled before any embedding started.",
            }
            session.add(run)
            session.commit()
            return None
        if run.status == EMBEDDING_RECONCILE_RUNNING:
            # Another worker already holds it; a duplicate message must not
            # start a second pass over the same entities.
            return None
        run.status = EMBEDDING_RECONCILE_RUNNING
        run.started_at = run.started_at or utcnow()
        run.error = None
        run.progress = {
            **dict(run.progress or {}),
            "stage": "starting",
            "contracts_completed": 0,
            "detail": "Reading the project's resolution contracts.",
        }
        session.add(run)
        session.commit()
        return (
            run.project_id,
            run.tenant_id,
            run.created_by,
            (run.progress or {}).get(MODEL_REQUESTER_KEY),
        )


def _cancel_requested(run_id: uuid.UUID, session_factory: SessionFactory) -> bool:
    with session_factory() as session:
        run = session.get(EntityEmbeddingReconcileRun, run_id)
        if run is None:
            raise EmbeddingReconcileCancelled()
        return run.cancel_requested_at is not None


def _write(run_id: uuid.UUID, session_factory: SessionFactory, **values: Any) -> None:
    with session_factory() as session:
        run = session.get(EntityEmbeddingReconcileRun, run_id)
        if run is None:
            logger.warning("entity embedding reconcile %s vanished mid-run", run_id)
            return
        for key, value in values.items():
            if key == "progress" and MODEL_REQUESTER_KEY in (run.progress or {}):
                value = {**value, MODEL_REQUESTER_KEY: run.progress[MODEL_REQUESTER_KEY]}
            setattr(run, key, value)
        session.add(run)
        session.commit()


def _merge_result(
    run_id: uuid.UUID,
    session_factory: SessionFactory,
    *,
    entity_type_name: str,
    stats: dict[str, int],
) -> None:
    with session_factory() as session:
        run = session.get(EntityEmbeddingReconcileRun, run_id)
        if run is None:
            logger.warning("entity embedding reconcile %s vanished mid-run", run_id)
            return
        run.results = {**dict(run.results or {}), entity_type_name: dict(stats)}
        session.add(run)
        session.commit()


def _tenant_filtered(stmt: Any, tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return stmt.where(col(EntityEmbeddingReconcileRun.tenant_id).is_(None))
    return stmt.where(col(EntityEmbeddingReconcileRun.tenant_id) == tenant_id)


def list_embedding_reconciles(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    limit: int = 20,
) -> Iterator[EntityEmbeddingReconcileRun]:
    stmt = (
        select(EntityEmbeddingReconcileRun)
        .where(col(EntityEmbeddingReconcileRun.project_id) == project_id)
        .order_by(col(EntityEmbeddingReconcileRun.created_at).desc())
        .limit(limit)
    )
    return iter(session.exec(_tenant_filtered(stmt, tenant_id)).all())


__all__ = [
    "EmbeddingReconcileCancelled",
    "EmbeddingReconcileConflictError",
    "active_embedding_reconcile",
    "create_queued_embedding_reconcile",
    "embedding_reconcile_payload",
    "execute_embedding_reconcile",
    "list_embedding_reconciles",
    "request_embedding_reconcile_cancel",
]
