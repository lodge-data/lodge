"""Recorded-scope lookup and restoration for ontology operation mutations."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from sqlmodel import Session, col, select

from backend.core.db.statement_budget import failure_record_budget
from backend.core.ontology.branch_scope import current_project_branch_id, project_branch_scope
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project

logger = logging.getLogger(__name__)


def in_recorded_scope(
    run: OntologyOperationRun,
    fn: Callable[[], Any],
    *,
    session: Session,
) -> Any:
    """Execute a mutation inside the operation run's recorded checkout.

    The run's scope is taken literally, including ``None`` for a Main run.
    The previous ``run.project_branch_id or current_project_branch_id()``
    fallback was invisible while every caller already stood in the run's
    scope, but it is wrong now that runs are reached by id across branches:
    for a Main run it kept the caller's branch, and the attribute-set guard
    then refused the write as "a Main resource mutated from this branch".

    ``session`` is required and is flushed before the scope exits. The
    attribute-set guard adjudicates a write at assignment, where the ambient
    scope is the run's, but the before-flush guard adjudicates against the
    ambient scope *at flush time*. A mutation applied inside the run's
    checkout and flushed outside it is therefore judged against the caller's
    scope and rejected as touching another branch's row. Flushing here keeps
    the write and its adjudication in one scope. The parameter is required
    rather than optional so this cannot be an invariant a caller forgets;
    the deeper fix is for the flush guard to adjudicate against the scope a
    row was dirtied under rather than the ambient one.
    """
    scope_id = run.project_branch_id
    if scope_id == current_project_branch_id():
        return fn()
    with project_branch_scope(scope_id):
        result = fn()
        session.flush()
        return result


def _tenant_consistent_select() -> Any:
    """Select operation runs whose tenant agrees with their project's.

    Both loaders here deliberately bypass the branch predicate, so the row is
    reached without the boundary that normally stands between scopes. The
    caller then authorizes against ``run.project_id`` -- but downstream code
    trusts ``run.tenant_id`` as a tenant filter in its own right
    (``operation_events_for_run``, and the email sender identity resolution),
    and that field is copied from the *target entity* at creation, not from
    the project. The two are independently sourced and a project-role check
    proves nothing about the second.

    Rather than leave that as an assumption, the join states it: a run whose
    tenant does not match its project's is not loadable by id at all.
    ``is_not_distinct_from`` rather than ``==`` so legacy NULL-tenant rows,
    which are matched by a NULL-tenant project, still resolve instead of
    silently disappearing.
    """
    return (
        select(OntologyOperationRun)
        .join(Project, col(Project.id) == col(OntologyOperationRun.project_id))
        .where(col(OntologyOperationRun.tenant_id).is_not_distinct_from(col(Project.tenant_id)))
    )


def load_operation_run(
    session: Session,
    run_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
) -> OntologyOperationRun | None:
    """Load an operation run regardless of which branch recorded it.

    ``ontology_operation_runs`` is an EXACT branch-scope table, so the ORM
    select hook narrows an ordinary ``session.get`` to the caller's current
    checkout only: Main sees Main rows, a branch sees its own, and neither
    sees the other. That is the right rule for reads of project *content*,
    but it is the wrong rule for acting on a run by id, because the decision
    surfaces enumerate runs across every branch (the SQL tool's view carries
    ``project_branch_id`` rather than filtering on it). A run listed from
    Main but recorded in a branch was therefore un-actionable: the lookup
    returned nothing and the caller reported "operation run not found" for a
    row the operator could plainly see.

    Callers pair this with ``in_recorded_scope`` so the mutation still runs
    inside the branch that owns the run. Finding it and acting on it are
    separate concerns; only the former crosses scopes.
    """
    statement = _tenant_consistent_select().where(col(OntologyOperationRun.id) == run_id)
    if project_id is not None:
        statement = statement.where(col(OntologyOperationRun.project_id) == project_id)
    return session.exec(statement.execution_options(include_all_project_branches=True)).first()


def load_operation_runs(
    session: Session,
    run_ids: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, OntologyOperationRun]:
    """Batch form of :func:`load_operation_run`, keyed by run id.

    The bulk decision endpoint accepts up to 500 ids, so looking each one up
    individually is 500 round trips for one request. Missing ids are simply
    absent from the mapping, which keeps the caller's per-id "not found"
    result row intact.
    """
    if not run_ids:
        return {}
    statement = _tenant_consistent_select().where(col(OntologyOperationRun.id).in_(run_ids))
    if project_id is not None:
        statement = statement.where(col(OntologyOperationRun.project_id) == project_id)
    rows = session.exec(statement.execution_options(include_all_project_branches=True)).all()
    return {row.id: row for row in rows}


def persist_recorded_failure(session: Session, run: Any) -> None:
    """Commit a failure that execution already recorded, before unwinding.

    ``_execute_operation_run_scoped`` sets status=failed and writes the failure
    event and state history *before* re-raising, so by the time an exception
    reaches a caller the record exists -- and dies with that session unless it
    is committed. An operator would then see a run stuck in `approved` with no
    reason, and nothing reacting to operation outcomes would ever learn it
    failed.

    Keyed on the run's status rather than the exception type on purpose. A
    validation error raised from inside an effect is caught by the same
    handler that marks the run failed, so it arrives having already produced a
    record worth keeping; a validation error raised by a guard *before*
    execution has not, and must still roll back cleanly.

    Safe to call after a database error: execution wraps its effects in a
    SAVEPOINT, so the transaction is usable again by the time we get here.
    """
    if not getattr(run, "_failure_recorded_this_call", False):
        # Either nothing was recorded, or the run was already failed before
        # this request touched it. Committing on the strength of the stored
        # status alone would flush whatever else the handler had dirtied --
        # e.g. approving an already-failed run raises, and the guard would
        # have committed the attempt.
        session.rollback()
        return
    try:
        # Under its own budget, like the record itself: a failure caused by
        # the caller's budget would otherwise have its commit refused too.
        with failure_record_budget():
            session.commit()
    except Exception:
        logger.exception(
            "failed to persist the failure record for operation run %s", getattr(run, "id", None)
        )
        session.rollback()


__all__ = [
    "in_recorded_scope",
    "load_operation_run",
    "load_operation_runs",
    "persist_recorded_failure",
]
