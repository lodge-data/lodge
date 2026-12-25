"""Offer committed pipeline runs to the worker; the scheduler recovers missed offers."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import event
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import SessionTransaction
from sqlmodel import Session

from backend.models.pipelines import ManagedPipelineRun

logger = logging.getLogger(__name__)
_PENDING = "pipeline_advances_after_commit"
_SAVEPOINTS = "pipeline_advance_savepoints"
Offer = tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None, uuid.UUID | None]


def queue_pipeline_advance(
    session: Session, run: ManagedPipelineRun, *, actor_id: uuid.UUID | None = None
) -> None:
    """Preserve the run's identity and branch until its scheduling transaction commits."""
    pending: dict[uuid.UUID, Offer] = session.info.setdefault(_PENDING, {})
    pending[run.id] = (
        run.id,
        run.tenant_id,
        actor_id if actor_id is not None else run.actor_id,
        run.project_branch_id,
    )


@event.listens_for(OrmSession, "after_commit")
def _offer_committed(session: OrmSession) -> None:
    if session.in_nested_transaction():
        return
    for run_id, tenant_id, actor_id, branch_id in session.info.pop(_PENDING, {}).values():
        try:
            from backend.core.ontology.branch_scope import selected_branch_scope
            from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance

            with selected_branch_scope(branch_id):
                enqueue_managed_pipeline_advance(
                    run_id=run_id,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    project_branch_id=branch_id,
                )
        except Exception:
            logger.exception("Could not offer pipeline run %s; scheduler will retry", run_id)


@event.listens_for(OrmSession, "after_transaction_create")
def _remember_savepoint(session: OrmSession, transaction: SessionTransaction) -> None:
    if transaction.nested:
        session.info.setdefault(_SAVEPOINTS, {})[transaction] = session.info.get(
            _PENDING, {}
        ).copy()


@event.listens_for(OrmSession, "after_rollback")
def _discard_rolled_back(session: OrmSession) -> None:
    nested = session.get_nested_transaction()
    if nested is None:
        session.info.pop(_PENDING, None)
    else:
        session.info[_PENDING] = session.info.get(_SAVEPOINTS, {}).get(nested, {}).copy()


@event.listens_for(OrmSession, "after_transaction_end")
def _forget_transaction(session: OrmSession, transaction: SessionTransaction) -> None:
    if transaction.parent is None:
        session.info.pop(_PENDING, None)
        session.info.pop(_SAVEPOINTS, None)
    else:
        session.info.get(_SAVEPOINTS, {}).pop(transaction, None)
