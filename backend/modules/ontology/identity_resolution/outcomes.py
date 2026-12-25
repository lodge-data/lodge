"""Canonical categorical resolution outcomes.

Entity resolution adjudicates each candidate pair into exactly one of five
categorical outcomes -- the label space of the M3 multi-outcome reranker
(``training/m3/datasets/certify_m3_multi_outcome_dataset.py``) and its
configured-LLM stand-in. There is no numeric match score: the outcome *is* the
decision. Specialization is directional -- it records which record is the
narrower (child) facet of the other broader (parent) entity.

Outcome -> disposition in the resolution run:

* ``same_entity``                  -> merge (candidate action ``auto_merge``)
* ``distinct``                     -> protected non-match (``cannot_link``)
* ``specialization_left_to_right`` -> ``specialization_of`` from=left  to=right
* ``specialization_right_to_left`` -> ``specialization_of`` from=right to=left
* ``insufficient_context``         -> human review queue
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

SAME_ENTITY = "same_entity"
DISTINCT = "distinct"
SPECIALIZATION_LEFT_TO_RIGHT = "specialization_left_to_right"
SPECIALIZATION_RIGHT_TO_LEFT = "specialization_right_to_left"
INSUFFICIENT_CONTEXT = "insufficient_context"

RESOLUTION_OUTCOMES = frozenset(
    {
        SAME_ENTITY,
        DISTINCT,
        SPECIALIZATION_LEFT_TO_RIGHT,
        SPECIALIZATION_RIGHT_TO_LEFT,
        INSUFFICIENT_CONTEXT,
    }
)

# The two directional specialization outcomes. Both create a ``specialization_of``
# relationship; they differ only in which side is the narrower/child endpoint.
SPECIALIZATION_OUTCOMES = frozenset({SPECIALIZATION_LEFT_TO_RIGHT, SPECIALIZATION_RIGHT_TO_LEFT})


@dataclass(frozen=True)
class PairResolution:
    """One adjudicator's categorical verdict on a single candidate pair.

    ``confidence`` is the adjudicator's own self-reported confidence in the outcome.
    It never feeds a threshold -- the outcome is applied directly -- and is retained
    only for audit. ``rationale`` is the adjudicator's short free-text justification.
    ``model`` names the language model that judged the pair, for the backends
    that use one; it is recorded with the decision.
    """

    outcome: str
    confidence: float
    rationale: str = ""
    model: str | None = None

    @classmethod
    def from_payload(cls, payload: Any) -> PairResolution:
        """Build a resolution from an adjudicator's raw ``{outcome, confidence,
        rationale}`` mapping, defaulting to insufficient_context (the safe review
        disposition) on anything malformed -- so a flaky adjudicator routes the pair
        to a human rather than merging or rejecting it on a bad response."""

        if not isinstance(payload, dict):
            return cls(INSUFFICIENT_CONTEXT, 0.0)
        outcome = str(payload.get("outcome") or "").strip().lower()
        if outcome not in RESOLUTION_OUTCOMES:
            outcome = INSUFFICIENT_CONTEXT
        raw_confidence = payload.get("confidence")
        try:
            confidence = (
                float(raw_confidence) if isinstance(raw_confidence, (int, float, str)) else 0.0
            )
        except (TypeError, ValueError):
            confidence = 0.0
        rationale = str(payload.get("rationale") or "").strip()
        return cls(outcome, min(max(confidence, 0.0), 1.0), rationale)


def specialization_endpoints(
    outcome: str,
    *,
    left_id: uuid.UUID,
    right_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Return ``(from_entity_id, to_entity_id)`` for a directional specialization.

    The ``specialization_of`` relationship points from the narrower (child) entity
    to the broader (parent) entity. ``left_to_right`` means the left record is the
    specialization of the right; ``right_to_left`` is the mirror.
    """

    if outcome == SPECIALIZATION_LEFT_TO_RIGHT:
        return left_id, right_id
    if outcome == SPECIALIZATION_RIGHT_TO_LEFT:
        return right_id, left_id
    raise ValueError(f"{outcome!r} is not a directional specialization outcome")


__all__ = [
    "DISTINCT",
    "INSUFFICIENT_CONTEXT",
    "PairResolution",
    "RESOLUTION_OUTCOMES",
    "SAME_ENTITY",
    "SPECIALIZATION_LEFT_TO_RIGHT",
    "SPECIALIZATION_OUTCOMES",
    "SPECIALIZATION_RIGHT_TO_LEFT",
    "specialization_endpoints",
]
