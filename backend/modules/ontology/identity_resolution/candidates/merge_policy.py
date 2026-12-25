"""Auto-merge / cannot-link / review-persistence policy knobs.

Split out of ``candidates.py``. Consumed by ``_score_and_classify_pairs``
and ``_probabilistic_candidates_from_db`` (both still in ``candidates.py``).
"""

from __future__ import annotations

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.outcomes import PairResolution

CANNOT_LINK_MIN_CONFIDENCE_KEY = "learned_scorer_cannot_link_min_confidence"

#: Distinct verdicts at or above this confidence are applied as terminal
#: non-matches; below it they go to human review.
#:
#: This replaces ``learned_scorer_disable_cannot_link``, which was all-or-
#: nothing: either every distinct verdict was applied or every one was parked,
#: whatever the adjudicator's confidence. On the archive corpus the parked side of
#: that switch meant ~192,000 decisions sat in a review queue, including pairs
#: the model called distinct at 0.999 -- "2nd Lieutenant" vs "First
#: Lieutenant", which no human needs to arbitrate.
#:
#: 0.0 means apply every distinct verdict, matching ``auto_apply_confidence``'s
#: default. A value above 1.0 parks all of them, which is how the old boolean
#: is expressed now that it is gone.
DEFAULT_CANNOT_LINK_MIN_CONFIDENCE = 0.0

AUTO_MERGE_MIN_CONFIDENCE_KEY = "learned_scorer_auto_merge_min_confidence"
AUTO_MERGE_BELOW_CONFIDENCE_FLOOR = "below_auto_merge_min_confidence"

#: Same-entity verdicts below this confidence go to review instead of merging.
#:
#: The counterpart to the cannot-link floor, and the asymmetry it fixes was
#: backwards in the dangerous direction: a distinct verdict at 0.94 was parked
#: for a human while a same-entity verdict at 0.29 merged straight into the
#: graph. Only one of those is irreversible.
#:
#: The archive corpus showed what that costs. The scorer was right -- it rated
#: ``C/FE`` vs ``C/FE/CH`` (a directorate and its own China branch) at 0.335,
#: and ``DCI`` vs ``DCI/DD/C`` at 0.349, correctly signalling doubt. Nothing
#: consulted those numbers, so each became a bridge edge, and transitive
#: closure welded the bridged clusters into one 13,171-member component whose
#: canonical entity carried 9,944 aliases. No single decision in that component
#: even named the canonical entity; the merges were all between other pairs.
#:
#: Defaults to 0.0 -- merge every same-entity verdict -- so existing
#: deployments keep their current behaviour and opt in per contract. That
#: default is deliberately conservative, not a recommendation: a corpus with
#: hierarchical names (org charts, chart-of-accounts codes, file paths) wants a
#: real floor here.
DEFAULT_AUTO_MERGE_MIN_CONFIDENCE = 0.0

AUTO_APPLY_ALL_M3_POLICY = "auto_apply_all_schema_valid_m3_decisions"


def _component_consensus_auto_apply(
    contract: EntityResolutionContract,
    resolution: PairResolution,
) -> bool:
    policy = contract.cluster_validation_policy or {}
    if not bool(policy.get("component_consensus_auto_apply", False)):
        return False
    try:
        minimum = float(policy.get("component_consensus_min_confidence", 0.995))
    except (TypeError, ValueError):
        return False
    return 0.0 <= minimum <= 1.0 and resolution.confidence >= minimum


def _auto_apply_all_m3_outcomes(contract: EntityResolutionContract) -> bool:
    policy = str((contract.metadata_json or {}).get("application_policy") or "")
    return policy in {AUTO_APPLY_ALL_M3_POLICY, "all_schema_valid_m3_decisions"}


def _review_persistence_enabled(contract: EntityResolutionContract) -> bool:
    """Whether this contract persists a review queue at all.

    Review-band candidates are undecided merge decisions that must reach
    adjudication, so they ALWAYS persist -- there is no numeric cap, because a
    cap would silently drop real candidates before they could be reviewed. The
    only opt-out is the explicit ``persist_review_samples=False`` policy, a
    deliberate operator choice to keep no review queue at all (e.g. deterministic-only
    contracts), not a volume limit.
    """

    return (contract.candidate_storage_policy or {}).get("persist_review_samples") is not False


def _contract_confidence_floor(
    contract: EntityResolutionContract,
    *,
    key: str,
    default: float,
) -> float:
    """Read a confidence floor from the contract.

    Read from the contract so it is versioned, branch-scoped and part of the
    adjudication policy fingerprint -- the same treatment every other knob that
    can change an outcome gets.
    """

    raw = (contract.metadata_json or {}).get(key)
    if raw is None:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        # Unparseable policy is not a reason to kill a run mid-shard, and it is
        # not a reason to silently automate either: fall back to the default.
        return default


def cannot_link_min_confidence(contract: EntityResolutionContract) -> float:
    """The confidence at which a distinct verdict stops needing a human."""

    return _contract_confidence_floor(
        contract,
        key=CANNOT_LINK_MIN_CONFIDENCE_KEY,
        default=DEFAULT_CANNOT_LINK_MIN_CONFIDENCE,
    )


def auto_merge_min_confidence(contract: EntityResolutionContract) -> float:
    """The confidence a same-entity verdict needs before it may merge."""

    return _contract_confidence_floor(
        contract,
        key=AUTO_MERGE_MIN_CONFIDENCE_KEY,
        default=DEFAULT_AUTO_MERGE_MIN_CONFIDENCE,
    )


def _truthy(raw: str) -> bool:
    return raw.strip().lower() in {"1", "true", "yes", "on"}
