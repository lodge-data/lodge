"""Close review proposals a newer completed run no longer produces.

A resolution run rewrites every proposal it re-proposes (the decision upsert
always sets ``updated_at``). A proposal for the run's type that the run did not
touch is one its candidate generation no longer reaches: after merges change
the blocking frontier, or after a scorer or contract change, older proposals
stay open in the review queue with verdicts the current policy would not give.

The automatic cleanup (``supersede_open_decisions_from_older_contracts``) only
fires when a run exhausts its candidate frontier. A converged run whose
embedding lane keeps surfacing fresh candidates never does, so the queue keeps
those stale rows. This is the operator's explicit version of that cleanup.

Superseding records no human verdict: the pair is not rejected, never becomes
terminal, and a later run that reaches it proposes it again.

A convergence cycle also runs this cleanup itself when it can vouch for the
whole queue (``supersede_after_converged_cycle``): it converged, and no pass
truncated candidates, skipped blocking shards, or left entities unsearched by
the embedding lane. Short of that, a proposal it skipped may still be current.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.ontology.resolution.helpers as helpers
from backend.core.ontology.branch_visibility import owned_by_clause, owner_of
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    EntityResolutionRun,
)
from backend.modules.ontology.asset_contracts.types import ENTITY_RESOLUTION_CONTRACT_WILDCARD
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError

_SAMPLE_SIZE = 10


@dataclass(frozen=True)
class UnrefreshedProposals:
    count: int
    sample: list[EntityResolutionDecision]


def _run_scope(run: EntityResolutionRun) -> None:
    if run.status != RESOLUTION_RUN_COMPLETED or run.started_at is None:
        raise InvalidResolutionDecisionError(
            "Only a completed resolution run can retire the proposals it did not refresh."
        )
    if (run.metadata_json or {}).get("resolution_cycle", {}).get("cycle_run_id"):
        raise InvalidResolutionDecisionError(
            "Pass the run you started, not one of its convergence passes."
        )
    cycle = (run.metadata_json or {}).get("resolution_cycle") or {}
    truncated = any(
        bool(item.get("candidate_pairs_truncated")) for item in cycle.get("passes") or []
    ) or bool((run.counts or {}).get("candidate_pairs_truncated"))
    if truncated:
        raise InvalidResolutionDecisionError(
            "That run truncated its candidate pairs, so a proposal it skipped may still be "
            "current. Run resolution again without truncation first."
        )


def _where(run: EntityResolutionRun) -> list:
    assert run.started_at is not None
    where = [
        col(EntityResolutionDecision.project_id) == run.project_id,
        col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED,
        col(EntityResolutionDecision.protected).is_(False),
        col(EntityResolutionDecision.updated_at) < run.started_at,
        owned_by_clause(EntityResolutionDecision, owner_of(run)),
        (
            col(EntityResolutionDecision.tenant_id).is_(None)
            if run.tenant_id is None
            else col(EntityResolutionDecision.tenant_id) == run.tenant_id
        ),
    ]
    if run.entity_type_name != ENTITY_RESOLUTION_CONTRACT_WILDCARD:
        where.append(col(EntityResolutionDecision.entity_type_name) == run.entity_type_name)
    return where


def preview_unrefreshed_proposals(
    session: Session, *, run: EntityResolutionRun
) -> UnrefreshedProposals:
    _run_scope(run)
    where = _where(run)
    count = session.exec(
        select(func.count()).select_from(EntityResolutionDecision).where(*where)
    ).one()
    sample = list(
        session.exec(
            select(EntityResolutionDecision)
            .where(*where)
            .order_by(col(EntityResolutionDecision.updated_at))
            .limit(_SAMPLE_SIZE)
        ).all()
    )
    return UnrefreshedProposals(count=int(count), sample=sample)


def supersede_unrefreshed_proposals(
    session: Session, *, run: EntityResolutionRun, actor_id: uuid.UUID | None
) -> int:
    _run_scope(run)
    return helpers.supersede_open_decisions(
        session,
        where=_where(run),
        retired_entity_id=None,
        actor_id=actor_id,
        note=f"superseded: not refreshed by completed resolution run {run.id}",
    )


def cycle_covered_every_candidate(passes: list[dict]) -> bool:
    """Whether every pass saw its whole candidate frontier."""

    if not passes:
        return False
    last = passes[-1]
    return (
        not any(bool(item.get("candidate_pairs_truncated")) for item in passes)
        and not any(bool(item.get("sql_blocking_truncated")) for item in passes)
        and not any(bool(item.get("activation_gate_blocked")) for item in passes)
        and int(last.get("blind_entities") or 0) == 0
        and int(last.get("saturated_entities") or 0) == 0
    )


def supersede_after_converged_cycle(
    session: Session,
    *,
    root: EntityResolutionRun,
    converged: bool,
    passes: list[dict],
) -> int:
    """Retire proposals a converged, fully covered cycle did not refresh.

    Called by the cycle itself before it records its terminal state, so the
    root is not yet ``completed`` and the operator checks in ``_run_scope`` do
    not apply; the coverage checks here replace them.
    """

    if not converged or root.started_at is None or not cycle_covered_every_candidate(passes):
        return 0
    return helpers.supersede_open_decisions(
        session,
        where=_where(root),
        retired_entity_id=None,
        actor_id=root.created_by,
        note=f"superseded: not refreshed by converged resolution run {root.id}",
    )


__all__ = [
    "UnrefreshedProposals",
    "cycle_covered_every_candidate",
    "supersede_after_converged_cycle",
    "preview_unrefreshed_proposals",
    "supersede_unrefreshed_proposals",
]
