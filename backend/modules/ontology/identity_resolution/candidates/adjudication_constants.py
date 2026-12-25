"""Backend-identity constants shared by every categorical adjudicator.

Split out of ``scoring_backends.py`` so it can be imported by the scoring
backend itself (``scoring_backends.py``) and by the LLM-judge dispatcher
(``llm_judge_dispatch.py``) without either importing the other.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.modules.ontology.identity_resolution.outcomes import PairResolution


@dataclass(frozen=True)
class PairResolutionResult:
    """Per-pair categorical adjudications from one scoring backend.

    ``outcomes`` maps ``"<left_uuid>:<right_uuid>"`` to a :class:`PairResolution`
    -- one of the five :data:`RESOLUTION_OUTCOMES`. There is no numeric match
    score: the outcome is the decision. ``error`` is set when the backend failed
    wholesale, so the caller can decide whether to hard-fail the run.
    """

    outcomes: dict[str, PairResolution]
    scoring_backend: str
    error: str | None = None


# The deterministic hard-identifier path (structural identity), the two
# categorical adjudicators, and one opt-in binary pre-scorer. Every backend
# emits RESOLUTION_OUTCOMES members -- none emits a numeric match score as its
# decision. The FS lane narrows that further to two of the five outcomes and
# defers the rest rather than guessing.
RESOLUTION_ENGINE_DETERMINISTIC_SQL = "sql_deterministic"
RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER = "learned_cross_encoder"
# The configured chat LLM as a pairwise adjudicator -- the M3 multi-outcome
# reranker's stand-in until M3 is served. Emits the same five categorical outcomes.
RESOLUTION_ENGINE_LLM_JUDGE = "llm_judge"
# Opt-in binary Fellegi-Sunter lane that runs BEFORE the categorical adjudicators
# on contracts that enable it. It emits only same_entity/distinct and omits every
# pair it is unsure about, so anything it cannot express -- both specialization
# outcomes -- falls through to M3. Never a default; see ``probabilistic_fs``.
RESOLUTION_ENGINE_PROBABILISTIC_FS = "probabilistic_fs"
# No adjudicator at all: the contract sends every candidate pair to a person
# (``pair_review``). Deliberately absent from SCALABLE_PROBABILISTIC_SCORING_BACKENDS
# below -- nothing was scored, and the run reports that honestly.
RESOLUTION_ENGINE_HUMAN_REVIEW = "human_review"

# The categorical adjudicator backends. A probabilistic run that scored with one of
# these did real adjudication; a run reporting any other backend (or none) did not,
# which the e2e audits/gates flag.
SCALABLE_PROBABILISTIC_SCORING_BACKENDS = frozenset(
    {
        RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
        RESOLUTION_ENGINE_LLM_JUDGE,
        # The FS lane is real adjudication for the pairs it decides -- a run that
        # used it did not skip scoring -- but it only ever decides the confident
        # binary tails and hands everything else to a categorical adjudicator.
        RESOLUTION_ENGINE_PROBABILISTIC_FS,
    }
)


def scalable_probabilistic_scoring_backend(scoring_backend: str | None) -> bool:
    return str(scoring_backend or "") in SCALABLE_PROBABILISTIC_SCORING_BACKENDS


def resolved_by_hard_constraints(summary: dict[str, Any]) -> bool:
    """Recognize a complete structural rejection pass, never a scoring fallback."""
    total = summary.get("candidate_pairs")
    return (
        isinstance(total, int)
        and total > 0
        and summary.get("candidate_pairs_rejected_before_scoring") == total
        and summary.get("candidate_pairs_adjudication_requested") == 0
        and summary.get("cannot_link") == total
        and not any(summary.get(key) for key in ("auto_merge", "review_total", "specialization"))
    )
