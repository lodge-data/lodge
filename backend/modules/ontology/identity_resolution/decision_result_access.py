"""Exact original resolution-run floors for copied decision and merge-history output."""

import uuid
from collections.abc import Sequence
from typing import Literal

from sqlalchemy.orm import load_only
from sqlmodel import Session, col, or_, select

from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.knowledge.entity_resolution_decisions import (
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.models.knowledge.ontology_graph_fact_proposals import OntologyGraphFactProposal
from backend.modules.ontology.identity_resolution.model_result_access import (
    require_resolution_run_model_reads,
)
from backend.modules.ontology.identity_resolution.model_result_errors import ModelResultWithheld
from backend.modules.ontology.identity_resolution.model_result_origin import (
    MODEL_RESULT_ORIGIN,
    model_origin_for_run,
    read_model_origin,
)


def _origin_run(session: Session, origin: dict) -> EntityResolutionRun:
    try:
        identifier = uuid.UUID(str(origin["run_id"]))
    except (KeyError, ValueError):
        raise ModelResultWithheld(409, "The original managed model run is invalid") from None
    run = session.get(EntityResolutionRun, identifier)
    if run is None or model_origin_for_run(run) != origin:
        raise ModelResultWithheld(409, "The original managed model execution is unavailable")
    return run


def require_decision_model_reads(
    session: Session,
    decisions: Sequence[EntityResolutionDecision],
    *,
    user: AuthUser,
    operation: Literal["read", "export"] = "read",
) -> None:
    """Human review does not remove the original model/input floor from its copied result."""
    original = {}
    for row in decisions:
        origin = read_model_origin(row.prediction_metadata)
        if origin is None:
            continue
        run = _origin_run(session, origin)
        if (
            row.resolution_run_id not in (None, run.id)
            or row.project_id != run.project_id
            or row.tenant_id != run.tenant_id
            or row.project_branch_id != run.project_branch_id
        ):
            raise ModelResultWithheld(409, "This decision's original model scope is unavailable")
        original[run.id] = run
    ids = {row.resolution_run_id for row in decisions if row.resolution_run_id is not None}
    if not ids and not original:
        return
    runs = {
        row.id: row
        for row in session.exec(
            select(EntityResolutionRun).where(col(EntityResolutionRun.id).in_(ids))
        ).all()
    }
    for decision in decisions:
        if decision.resolution_run_id is None:
            continue
        linked_run = runs.get(decision.resolution_run_id)
        if linked_run is None or (
            linked_run.project_id != decision.project_id
            or linked_run.tenant_id != decision.tenant_id
            or linked_run.project_branch_id != decision.project_branch_id
        ):
            raise ModelResultWithheld(
                409, "This decision's original resolution evidence is unavailable"
            )
    require_resolution_run_model_reads(
        session, list({**runs, **original}.values()), user=user, operation=operation
    )


def require_history_model_reads(
    session: Session,
    histories: Sequence[EntityMergeHistory],
    *,
    user: AuthUser,
) -> None:
    original = {}
    for row in histories:
        origin = read_model_origin(row.relationship_rebase_summary)
        if origin is None:
            continue
        run = _origin_run(session, origin)
        if (row.project_id, row.tenant_id, row.project_branch_id) != (
            run.project_id,
            run.tenant_id,
            run.project_branch_id,
        ):
            raise ModelResultWithheld(409, "This merge's original model scope is unavailable")
        original[run.id] = run
    ids = {row.decision_id for row in histories if row.decision_id is not None}
    if not ids and not original:
        return
    decisions = {
        row.id: row
        for row in session.exec(
            select(EntityResolutionDecision).where(col(EntityResolutionDecision.id).in_(ids))
        ).all()
    }
    for history in histories:
        if history.decision_id is None:
            continue
        decision = decisions.get(history.decision_id)
        if decision is None or (
            decision.project_id != history.project_id
            or decision.tenant_id != history.tenant_id
            or decision.project_branch_id != history.project_branch_id
        ):
            raise ModelResultWithheld(
                409, "This merge's original resolution evidence is unavailable"
            )
    require_decision_model_reads(session, list(decisions.values()), user=user)
    require_resolution_run_model_reads(session, list(original.values()), user=user)


def require_candidate_model_reads(
    session: Session, candidates: Sequence[EntityResolutionCandidate], *, user: AuthUser
) -> None:
    ids = {row.run_id for row in candidates}
    if not ids:
        return
    runs = {
        row.id: row
        for row in session.exec(
            select(EntityResolutionRun).where(col(EntityResolutionRun.id).in_(ids))
        ).all()
    }
    if len(runs) != len(ids) or any(
        row.project_id != runs[row.run_id].project_id
        or row.tenant_id != runs[row.run_id].tenant_id
        or row.project_branch_id != runs[row.run_id].project_branch_id
        for row in candidates
    ):
        raise ModelResultWithheld(
            409, "The selected candidate's original model scope is unavailable"
        )
    require_resolution_run_model_reads(session, list(runs.values()), user=user)


def require_project_decision_model_reads(
    session: Session, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None, user: AuthUser
) -> None:
    """Admit every distinct run/origin floor in the complete scoped population."""
    # The decision guard reads only scope, run and managed origin. Thousands
    # of decisions sharing those values have the same floor; retain an actual
    # representative row for each combination, including malformed origins or
    # mismatched run/branch links, rather than rereading every 500-row page.
    identity = (
        col(EntityResolutionDecision.project_branch_id),
        col(EntityResolutionDecision.resolution_run_id),
        col(EntityResolutionDecision.prediction_metadata).op("->")(MODEL_RESULT_ORIGIN),
    )
    identifiers = (
        select(col(EntityResolutionDecision.id))
        .where(
            EntityResolutionDecision.project_id == project_id,
            EntityResolutionDecision.tenant_id == tenant_id,
            exact_branch_scope_clause(EntityResolutionDecision),
            or_(
                col(EntityResolutionDecision.resolution_run_id).is_not(None),
                col(EntityResolutionDecision.prediction_metadata).op("?")(MODEL_RESULT_ORIGIN),
            ),
        )
        .distinct(*identity)
        .order_by(*identity, col(EntityResolutionDecision.id))
        .cte("decision_model_floor_ids")
        .prefix_with("MATERIALIZED")
    )
    statement = (
        select(EntityResolutionDecision)
        .where(col(EntityResolutionDecision.id).in_(select(identifiers.c.id)))
        .options(
            load_only(
                *(
                    getattr(EntityResolutionDecision, name)
                    for name in (
                        "id",
                        "project_id",
                        "tenant_id",
                        "project_branch_id",
                        "resolution_run_id",
                        "prediction_metadata",
                    )
                )
            )
        )
        .execution_options(yield_per=500)
    )
    rows = session.exec(statement)
    try:
        for batch in rows.partitions(500):
            require_decision_model_reads(session, batch, user=user)
    finally:
        rows.close()


def require_proposal_model_reads(
    session: Session,
    proposals: Sequence[OntologyGraphFactProposal],
    *,
    user: AuthUser,
    operation: Literal["read", "export"] = "read",
) -> list[EntityResolutionDecision]:
    """Specialization repairs retain the exact reviewed decision they cite."""
    sources = []
    for proposal in proposals:
        raw_id = (proposal.review_policy or {}).get("source_resolution_decision_id")
        if raw_id is None:
            continue
        try:
            decision_id = uuid.UUID(str(raw_id))
        except ValueError:
            raise ModelResultWithheld(
                409, "This proposal's original resolution evidence is invalid"
            ) from None
        decision = session.get(EntityResolutionDecision, decision_id)
        if decision is None or (
            decision.project_id != proposal.project_id
            or decision.tenant_id != proposal.tenant_id
            or decision.project_branch_id != proposal.project_branch_id
        ):
            raise ModelResultWithheld(
                409, "This proposal's original resolution evidence is unavailable"
            )
        sources.append(decision)
    require_decision_model_reads(session, sources, user=user, operation=operation)
    return sources
