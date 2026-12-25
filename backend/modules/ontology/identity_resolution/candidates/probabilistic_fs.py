"""Binary Fellegi-Sunter pair scoring: a cheap opt-in lane below M3.

WHY THIS EXISTS
---------------
The M3 cross-encoder adjudicates all five :data:`RESOLUTION_OUTCOMES`, which is
what you want for messy, prose-shaped records. It is overkill for a structured
corpus where two rows for the same real-world entity are near-identical by
construction -- a roster where the same athlete appears each season with the
same name, team and class. Paying a served 4B transformer per pair to confirm
"these two rows are obviously the same person" is wasted money and wall-clock.

Fellegi-Sunter is the classical answer to exactly that shape: score a discrete
comparison vector per pair, fit the agreement/disagreement probabilities by EM,
and read off a match weight. It is what Splink implements. Splink itself is not
usable here -- 4.x hard-depends on python-igraph (GPL), which Lodge's
redistribution policy disallows, and the connected-components clustering that
igraph provides is already done in-house. The statistics live in Lodge's own
Apache-2.0 library, ``oss/lodge-linkage`` (published as ``lodge-linkage``); this
module is the Lodge policy around it: which contracts may run it, how its
verdicts map onto resolution outcomes, and what an audit row says.

THIS BACKEND IS BINARY. READ THIS BEFORE ENABLING IT.
-----------------------------------------------------
Fellegi-Sunter models one question: match or non-match. It has no way to
express ``specialization_left_to_right`` or ``specialization_right_to_left``,
and it never emits ``insufficient_context``. It therefore returns exactly two
outcomes -- :data:`SAME_ENTITY` and :data:`DISTINCT` -- and DEFERS every pair it
is not confident about by simply omitting it from the result.

Deferral is most of the safety story but NOT all of it, and the difference
matters. A specialization pair is usually similar-but-not-identical, so it
usually lands in the uncertain band and falls through to M3, which can express
that outcome. "Usually" is doing real work in that sentence: FS only sees the
fields named in ``comparisons``. A parent and its own narrower facet that agree
on every CONFIGURED field and differ only on an unconfigured one (season, role,
position) produce exactly the vector a true duplicate produces, and would be
merged.

Nothing in the maths can distinguish those two cases -- only the shape of the
ontology can. So enabling this lane requires the operator to assert, explicitly
and per contract, that the entity type has no parent/child facets
(``acknowledged_binary_entity_type``). That assertion is a fact only the person
who modelled the ontology knows; the code refuses to guess it, and refuses to
run without it.

Two consequences follow, and both are deliberate:

* It is **never** the default. It is enabled per resolution contract, under
  ``metadata_json["binary_fs_scorer"]["enabled"]``, and is off everywhere else.
  Enabling additionally requires ``acknowledged_binary_entity_type: true``, so
  turning it on is never a one-flag accident.
* Its thresholds default to deliberately extreme values (0.99 / 0.01). Loosening
  them is what would let a specialization pair clear the match band, so the
  defaults are set where only near-duplicates pass, and the operator who widens
  them is making that trade knowingly.

Use it for contracts whose entity type is genuinely binary -- people on a
roster, SKUs in a catalogue, addresses in a file. Do not use it where an entity
type models parent/child facets.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from lodge_linkage.comparisons import Comparison
from lodge_linkage.comparisons import compare_pair as _compare_records
from lodge_linkage.linker import (
    DEFAULT_MATCH_THRESHOLD,
    DEFAULT_NON_MATCH_THRESHOLD,
    MATCH,
    NON_MATCH,
    Decision,
    Thresholds,
    link,
)

from backend.modules.ontology.identity_resolution.candidates.adjudication_constants import (
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    SAME_ENTITY,
    PairResolution,
)

logger = logging.getLogger(__name__)

# The scorer's behavior revision. Every FS verdict records it in its decision's
# ``prediction_metadata``. A machine rejection recorded under an earlier
# revision is not terminal for a run that has an adjudicator: the current FS
# re-scores it, a DISTINCT it still reaches is re-stamped, and anything else
# goes to M3 or the LLM judge (``decisions/stale_fs_rejections.py``). Bump it
# with any change here, or in the levels and model modules, that can turn the
# same pair into a different verdict.
#   2: a field blank on either side carries no evidence (it was DISAGREE).
#   3: ``required`` comparisons; punctuation always split tokens.
#   4: punctuation splits tokens only where a comparison sets
#      ``split_on_punctuation``; whitespace is the default again.
#   5: ``distinct_on_mismatch`` turns a required field's disagreement into a
#      DISTINCT verdict.
#   6: a spelling variant on a similarity-scored field is never DISTINCT
#      (one typo used to read as two different names); FS-undecided pairs
#      always go to the configured adjudicator.
#   7: the posterior conditions on blocking (the non-match term is
#      u / candidate_share, see ``lodge_linkage.model.non_match_likelihood``)
#      and the random-pair u is add-half smoothed. Both used to inflate match
#      odds; on FEBRL4 together they slid EM to lambda 1.0 and matched every
#      candidate pair. A pair with no disagreeing field is never DISTINCT (a
#      pair agreeing on every field present could be rejected).
#   8: an abbreviated form on a similarity-scored field is never DISTINCT:
#      "Illinois State Univ."/"Illinois State University" and
#      "Wofford"/"Wofford College" read as two different names and were
#      rejected at p=0 (``lodge_linkage.comparisons.is_abbreviation``).
BINARY_FS_SCORER_REVISION = 8
#: ``prediction_metadata`` key holding the revision that produced a verdict.
BINARY_FS_REVISION_METADATA_KEY = "binary_fs_scorer_revision"

# Config key on ``EntityResolutionContract.metadata_json``. Living in metadata
# rather than a first-class column is the point: this is an advanced per-contract
# opt-in, not a headline setting that invites being switched on by default.
BINARY_FS_CONFIG_KEY = "binary_fs_scorer"

# What happens to the verdicts this lane does reach. "apply" lets a confident
# same_entity merge and a confident distinct cannot-link, which is why it needs
# the operator's binary-entity acknowledgement. "propose" turns every verdict
# into a review item that carries the lane's lean, so FS only sorts the queue:
# nothing it says becomes terminal, the acknowledgement is not needed, and an
# agent may enable it.
FS_DECISIONS_APPLY = "apply"
FS_DECISIONS_PROPOSE = "propose"
_FS_DECISIONS = (FS_DECISIONS_APPLY, FS_DECISIONS_PROPOSE)


class FSComparison(Comparison):
    """A library :class:`Comparison` with Lodge's contract-metadata reader."""

    @classmethod
    def from_config(cls, raw: Any) -> "FSComparison":
        if isinstance(raw, str):
            return cls(field=raw)
        if not isinstance(raw, dict) or not raw.get("field"):
            raise ValueError("binary_fs_scorer comparison needs a 'field'")
        threshold = raw.get("close_threshold", 0.9)
        try:
            return cls(
                field=str(raw["field"]),
                close_threshold=None if threshold is None else float(threshold),
                **{
                    name: raw.get(name, False)
                    for name in ("required", "split_on_punctuation", "distinct_on_mismatch")
                },
            )
        except ValueError as exc:
            raise ValueError(f"binary_fs_scorer {exc}") from exc


@dataclass(frozen=True)
class BinaryFSConfig:
    """Resolved per-contract configuration for this lane."""

    enabled: bool
    comparisons: tuple[Comparison, ...]
    thresholds: Thresholds
    acknowledged_binary_entity_type: bool = False
    decisions: str = FS_DECISIONS_APPLY

    @property
    def proposes_only(self) -> bool:
        return self.enabled and self.decisions == FS_DECISIONS_PROPOSE

    @classmethod
    def from_contract_metadata(cls, metadata: Any) -> "BinaryFSConfig":
        """Read the opt-in block. Absent or ``enabled: false`` yields disabled.

        Deliberately strict once enabled: a contract that turns this on without
        naming the fields to compare has said nothing about what "the same" means
        for its entity type, and guessing would be worse than refusing.
        """
        raw = metadata.get(BINARY_FS_CONFIG_KEY) if isinstance(metadata, dict) else None
        if not isinstance(raw, dict) or raw.get("enabled") is not True:
            return cls(False, (), Thresholds())

        decisions = raw.get("decisions", FS_DECISIONS_APPLY)
        if decisions not in _FS_DECISIONS:
            raise ValueError(
                f"binary_fs_scorer decisions must be one of {list(_FS_DECISIONS)}; "
                f"got {decisions!r}"
            )
        acknowledged = raw.get("acknowledged_binary_entity_type") is True
        # Identity, not truthiness: ``"enabled": "no"`` is a string and truthy,
        # and a scorer that merges customer records must not switch on because
        # someone wrote the wrong JSON type. Proposals decide nothing, so only a
        # lane that applies its verdicts needs the acknowledgement.
        if decisions == FS_DECISIONS_APPLY and not acknowledged:
            raise ValueError(
                "binary_fs_scorer cannot express specialization outcomes, so it may only "
                "run on an entity type with no parent/child facets. Set "
                "'acknowledged_binary_entity_type': true to assert that for this contract."
            )
        comparisons = tuple(FSComparison.from_config(c) for c in (raw.get("comparisons") or ()))
        if not comparisons:
            raise ValueError(
                "binary_fs_scorer is enabled but lists no comparisons; name the fields "
                "that make two records the same entity for this contract"
            )
        # Only near-duplicates clear the default tails. The uncertain band
        # between them is the whole safety mechanism: it is what sends anything
        # this model cannot express, a specialization pair above all, to M3.
        try:
            thresholds = Thresholds(
                match=float(raw.get("match_threshold", DEFAULT_MATCH_THRESHOLD)),
                non_match=float(raw.get("non_match_threshold", DEFAULT_NON_MATCH_THRESHOLD)),
            )
        except ValueError as exc:
            raise ValueError(
                f"binary_fs_scorer match_threshold/non_match_threshold: {exc}. "
                "The uncertain band is what defers everything this model cannot express to M3."
            ) from exc
        return cls(True, comparisons, thresholds, acknowledged, decisions)


def fs_record(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Flatten an entity snapshot into the flat record the library compares.

    A comparison may name a top-level snapshot field (``canonical_name``) or an
    entity property (``team``). The top level wins when both carry the key,
    even when its value is blank.
    """
    properties = snapshot.get("properties")
    if not isinstance(properties, dict):
        return dict(snapshot)
    return {**properties, **snapshot}


def compare_pair(
    left: dict[str, Any], right: dict[str, Any], comparisons: Sequence[Comparison]
) -> tuple[int, ...]:
    """The comparison vector for two entity snapshots (not flat records)."""
    return _compare_records(fs_record(left), fs_record(right), comparisons)


def run_binary_fs_pair_scores(
    *,
    entities: Iterable[Any],
    pair_keys: set[str],
    config: BinaryFSConfig,
    entity_snapshot: Any,
) -> PairResolutionResult:
    """Score ``pair_keys`` and return ONLY the confidently binary verdicts.

    Pairs in the uncertain band are omitted from ``outcomes`` entirely. The
    caller treats an absent key as "not adjudicated here" and passes it down the
    cascade to M3 -- which is how a specialization pair, which this model cannot
    express, reaches a scorer that can.

    u is sampled from the entities that appear in ``pair_keys``, in the order
    they first appear across the sorted keys. That order is part of the
    scorer's revision: the sample is seeded, so changing it changes verdicts.

    The batch is the population. u, the comparable pairs (every pair of these
    entities) and the blocking share all describe the same entities, so the
    blocking-conditioned posterior is self-consistent whatever the batch size.
    A batch missing some of its candidate pairs (already decided, or cut by the
    batch limit) understates the blocking share, which strengthens the
    correction and leans verdicts toward undecided, never toward a merge.
    Pairs left undecided go to M3, or to the LLM judge when M3 is not served,
    and reach the review queue only when neither exists.
    """
    if not config.enabled:
        return PairResolutionResult(outcomes={}, scoring_backend=RESOLUTION_ENGINE_PROBABILISTIC_FS)

    by_id = {str(entity.id): entity for entity in entities}
    records: dict[str, dict[str, Any]] = {}
    pair_key_by_ids: dict[tuple[str, str], str] = {}
    for key in sorted(pair_keys):
        left_id, _, right_id = key.partition(":")
        left = by_id.get(left_id)
        right = by_id.get(right_id)
        if left is None or right is None:
            continue
        for entity_id, entity in ((left_id, left), (right_id, right)):
            if entity_id not in records:
                records[entity_id] = fs_record(entity_snapshot(entity))
        pair_key_by_ids[(left_id, right_id)] = key

    if not pair_key_by_ids:
        return PairResolutionResult(outcomes={}, scoring_backend=RESOLUTION_ENGINE_PROBABILISTIC_FS)

    result = link(records, list(pair_key_by_ids), config.comparisons, config.thresholds)
    if not result.u_from_random_pairs:
        logger.info(
            "binary FS lane: only %d entities, too few to sample non-match pairs; "
            "u was fitted from the candidates under the classical posterior",
            len(records),
        )

    outcomes = {
        pair_key_by_ids[(decision.left, decision.right)]: _pair_resolution(decision)
        for decision in result.decisions
        if decision.outcome in (MATCH, NON_MATCH)
    }
    undecided = result.undecided
    logger.info(
        "binary FS lane: scored=%d decided=%d deferred=%d (near misses %d) lambda=%.4f",
        len(pair_key_by_ids),
        len(outcomes),
        len(undecided),
        sum(1 for decision in undecided if decision.near_miss_field),
        result.model.lambda_,
    )
    return PairResolutionResult(
        outcomes=outcomes, scoring_backend=RESOLUTION_ENGINE_PROBABILISTIC_FS
    )


def _pair_resolution(decision: Decision[str]) -> PairResolution:
    if decision.outcome == MATCH:
        return PairResolution(
            outcome=SAME_ENTITY,
            confidence=decision.probability,
            rationale=_weight_rationale(decision),
        )
    if decision.mismatch_field is not None:
        return PairResolution(
            outcome=DISTINCT,
            confidence=1.0,
            rationale=(
                "Fellegi-Sunter binary lane: required field "
                f"'{decision.mismatch_field}' disagrees and the contract treats that as "
                f"distinct; comparison vector {list(decision.vector)}"
            ),
        )
    return PairResolution(
        outcome=DISTINCT,
        confidence=1.0 - decision.probability,
        rationale=_weight_rationale(decision),
    )


def _weight_rationale(decision: Decision[str]) -> str:
    return (
        f"Fellegi-Sunter binary lane: p(match)={decision.probability:.4f}, "
        f"match weight {decision.weight_bits:+.2f} bits, "
        f"comparison vector {list(decision.vector)}"
    )


__all__ = [
    "BINARY_FS_CONFIG_KEY",
    "BINARY_FS_REVISION_METADATA_KEY",
    "BINARY_FS_SCORER_REVISION",
    "FS_DECISIONS_APPLY",
    "FS_DECISIONS_PROPOSE",
    "BinaryFSConfig",
    "FSComparison",
    "compare_pair",
    "run_binary_fs_pair_scores",
]
