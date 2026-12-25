"""Adjudicate the standing review backlog with the LLM judge.

The judge normally runs inline: a pass escalates the pairs M3 was unsure about,
and that is all it ever sees. Pairs already sitting in review were escalated
during a run that had no judge configured, so nothing revisits them -- on the
archive project that left 20,194 uncertain pairs no future pass will re-ask.

This walks that backlog. It is deliberately a separate entry point rather than
something a resolution pass does implicitly: it spends money per pair, so the
caller states a ceiling and gets told what was spent.

Decisions are not written here. The judge's verdict is recorded onto the
candidate's evidence and then the existing plan/import path turns it into a
decision -- ``import_review_action_rows`` is the only thing in the codebase
that mutates decisions, and it validates every row. Bypassing it to write
decisions directly would be a second, unvalidated mutation path for exactly the
data that most needs the validation.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import aliased
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
)
from backend.models.knowledge.identity_resolution_constants import (
    CROSS_PROJECT_LINK_SOURCE_KIND,
)
from backend.modules.ontology.identity_resolution.candidates.llm_judge_dispatch import (
    run_llm_judge_pair_scores,
)
from backend.modules.ontology.identity_resolution.review_actions import (
    MAX_REVIEW_ACTION_BATCH_ROWS,
    import_review_action_rows,
    plan_review_action_rows_from_model_evidence,
)

logger = logging.getLogger(__name__)

JUDGE_BACKLOG_PACKAGE_ID = "lodge-judge-backlog-drain"

# Packets are adjudicated as connected components, so a batch wants to be big
# enough for a component to hold together and small enough that one failure
# does not cost the whole run. It is also capped by the importer's own limit.
DEFAULT_JUDGE_BATCH_SIZE = 200


@dataclass
class JudgeBacklogResult:
    considered: int = 0
    judged: int = 0
    accepted: int = 0
    rejected: int = 0
    left_for_review: int = 0
    batches: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)

    def as_metadata(self) -> dict[str, Any]:
        return {
            "considered": self.considered,
            "judged": self.judged,
            "accepted": self.accepted,
            "rejected": self.rejected,
            "left_for_review": self.left_for_review,
            "batches": self.batches,
            "errors": self.errors[:20],
        }


def drain_review_backlog_with_judge(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type_name: str | None = None,
    max_pairs: int,
    batch_size: int = DEFAULT_JUDGE_BATCH_SIZE,
    actor_id: uuid.UUID | None = None,
    apply: bool = True,
    min_confidence: float = 0.0,
    require_shared_source_document: bool = False,
) -> JudgeBacklogResult:
    """Send queued review pairs to the judge and settle what it decides.

    ``max_pairs`` is required and has no default. Every pair costs an LLM call,
    so the ceiling is the caller's to state rather than something inherited
    from a constant nobody revisits.

    ``min_confidence`` defaults to 0.0 because the judge's own verdict is the
    decision -- a second threshold on top of it would re-park pairs in the
    queue they were just paid to leave. Raise it to keep the marginal ones.

    ``require_shared_source_document`` restricts the drain to pairs whose two
    entities appear in at least one document together. A first 200-pair sample
    over the unrestricted queue returned 69% still-unsure: the judge cannot
    identify two things it has no co-occurring text for, any more than M3
    could. Co-occurrence is the cheap proxy for "there is something here to
    reason over", so this is the slice worth paying for.
    """

    result = JudgeBacklogResult()
    batch_size = max(1, min(batch_size, MAX_REVIEW_ACTION_BATCH_ROWS))
    # A pair the judge leaves unsure keeps its proposed decision, so the next
    # batch would select it again and pay for the same verdict. The judge is
    # asked once per drain.
    seen: set[str] = set()

    while result.considered < max_pairs:
        remaining = max_pairs - result.considered
        rows = _next_batch(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_type_name=entity_type_name,
            limit=min(batch_size, remaining),
            exclude_pair_keys=seen,
            require_shared_source_document=require_shared_source_document,
        )
        if not rows:
            break
        result.batches += 1
        result.considered += len(rows)
        seen.update(candidate.pair_key for candidate, _ in rows)

        entities = _entities_for(session, rows=rows)
        pair_keys = {candidate.pair_key for candidate, _ in rows}
        judged = run_llm_judge_pair_scores(
            session,
            entities=entities,
            pair_keys=pair_keys,
            tenant_id=tenant_id,
        )
        if judged is None:
            # No agent configured: nothing to drain, and continuing would spin
            # through the whole backlog producing nothing.
            result.errors.append({"error": "no LLM judge agent is configured"})
            break

        applied_verdicts = _record_verdicts(rows=rows, judged=judged)
        result.judged += applied_verdicts
        session.flush()

        plan = plan_review_action_rows_from_model_evidence(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_type_name=entity_type_name,
            package_id=JUDGE_BACKLOG_PACKAGE_ID,
            limit=len(rows),
            min_merge_confidence=min_confidence,
            min_distinct_confidence=min_confidence,
        )
        if not plan.actions:
            result.left_for_review += len(rows)
            session.commit()
            continue

        imported = import_review_action_rows(
            session,
            rows=plan.actions,
            project_id=project_id,
            tenant_id=tenant_id,
            actor_id=actor_id,
            apply=apply,
            batch_id=JUDGE_BACKLOG_PACKAGE_ID,
        )
        result.accepted += int(imported.stats.get("accept_decision", 0) or 0)
        result.rejected += int(imported.stats.get("reject_decision", 0) or 0)
        result.left_for_review += max(0, len(rows) - len(plan.actions))
        if imported.errors:
            result.errors.extend(imported.errors[:5])
        session.commit()
        logger.info(
            "judge backlog drain: considered=%d judged=%d accepted=%d rejected=%d",
            result.considered,
            result.judged,
            result.accepted,
            result.rejected,
        )

    return result


def _next_batch(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type_name: str | None,
    limit: int,
    exclude_pair_keys: set[str] | None = None,
    require_shared_source_document: bool = False,
) -> list[tuple[EntityResolutionCandidate, EntityResolutionDecision]]:
    """Queued pairs still awaiting a verdict.

    Joined to the decision the same way the planner joins, so a candidate whose
    decision has already been settled is never re-judged and never paid for
    twice.
    """

    stmt = (
        select(EntityResolutionCandidate, EntityResolutionDecision)
        .join(
            EntityResolutionDecision,
            col(EntityResolutionCandidate.decision_id) == col(EntityResolutionDecision.id),
        )
        .where(col(EntityResolutionCandidate.project_id) == project_id)
        .where(col(EntityResolutionCandidate.tenant_id) == tenant_id)
        .where(col(EntityResolutionDecision.project_id) == project_id)
        .where(col(EntityResolutionDecision.tenant_id) == tenant_id)
        .where(col(EntityResolutionCandidate.action) == RESOLUTION_CANDIDATE_REVIEW)
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED)
        # A cross-project match is linked in the review queue, never judged into a merge.
        .where(col(EntityResolutionCandidate.source_kind) != CROSS_PROJECT_LINK_SOURCE_KIND)
        .where(col(EntityResolutionCandidate.source_entity_id).is_not(None))
        .where(col(EntityResolutionCandidate.candidate_entity_id).is_not(None))
        .order_by(col(EntityResolutionCandidate.score).desc())
        .limit(limit)
    )
    if entity_type_name:
        stmt = stmt.where(col(EntityResolutionCandidate.entity_type_name) == entity_type_name)
    if exclude_pair_keys:
        stmt = stmt.where(col(EntityResolutionCandidate.pair_key).not_in(exclude_pair_keys))
    if require_shared_source_document:
        source_entity = aliased(Entity)
        candidate_entity = aliased(Entity)
        stmt = (
            stmt.join(
                source_entity,
                col(source_entity.id) == col(EntityResolutionCandidate.source_entity_id),
            )
            .join(
                candidate_entity,
                col(candidate_entity.id) == col(EntityResolutionCandidate.candidate_entity_id),
            )
            .where(
                col(source_entity.source_documents).op("&&")(col(candidate_entity.source_documents))
            )
        )
    return list(session.exec(stmt))


def _entities_for(
    session: Session,
    *,
    rows: list[tuple[EntityResolutionCandidate, EntityResolutionDecision]],
) -> list[Entity]:
    ids: set[uuid.UUID] = set()
    for candidate, _ in rows:
        if candidate.source_entity_id is not None:
            ids.add(candidate.source_entity_id)
        if candidate.candidate_entity_id is not None:
            ids.add(candidate.candidate_entity_id)
    if not ids:
        return []
    return list(session.exec(select(Entity).where(col(Entity.id).in_(ids))))


def _record_verdicts(
    *,
    rows: list[tuple[EntityResolutionCandidate, EntityResolutionDecision]],
    judged: Any,
) -> int:
    """Write the judge's verdict onto the candidate the planner will read.

    The judge's outcome replaces M3's on the evidence, and the previous verdict
    is kept alongside it: the whole reason these pairs are here is that M3 was
    unsure, and losing what it said would erase why the pair was escalated.
    """

    applied = 0
    for candidate, _ in rows:
        resolution = judged.outcomes.get(candidate.pair_key)
        if resolution is None:
            continue
        evidence = dict(candidate.evidence or {})
        evidence["superseded_outcome"] = evidence.get("outcome")
        evidence["superseded_confidence"] = evidence.get("confidence")
        evidence["outcome"] = resolution.outcome
        evidence["confidence"] = resolution.confidence
        evidence["rationale"] = resolution.rationale
        evidence["scoring_backend"] = judged.scoring_backend
        candidate.evidence = evidence
        applied += 1
    return applied


__all__ = [
    "DEFAULT_JUDGE_BATCH_SIZE",
    "JUDGE_BACKLOG_PACKAGE_ID",
    "JudgeBacklogResult",
    "drain_review_backlog_with_judge",
]
