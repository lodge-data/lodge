"""Entities whose names cannot discriminate, measured rather than listed.

An entity that M3 finds uncertain against hundreds of others does not have a
hard identity question attached to it -- it has a name that carries no
identifying information. On the archive corpus these are ``classified message``,
``Wife``, ``DIRECTOR``, ``personal automobile``, ``PROJECT``: category
descriptions the extractor promoted into entities. One of them sits in 954
uncertain pairs by itself, and 4,572 of them account for 74% of the entire
uncertain queue.

Sending those pairs to an LLM judge buys nothing. The judge either answers
"insufficient context" -- which is what M3 already said, at a much higher price
-- or it manufactures a confident answer, which is worse than no answer.

Degree is used instead of a stop-list on purpose. A word list ("message",
"wife", "automobile") encodes one corpus's noise, does not transfer, and rots
as extraction changes. Degree is read from this project's own adjudications: if
a name is ambiguous against a hundred things, it is not discriminating,
whatever the word happens to be.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionContract,
)
from backend.modules.ontology.identity_resolution.outcomes import INSUFFICIENT_CONTEXT

NON_DISCRIMINATIVE_MIN_DEGREE_KEY = "judge_non_discriminative_min_degree"

# 50 is where the curve turns on the corpus this was built against: >=100
# excludes half the uncertain queue, >=50 excludes 74%, and >=25 excludes 94%
# -- by 25 it is catching entities that are legitimately ambiguous (a real
# person with a common surname) rather than generic. Zero disables the filter.
DEFAULT_NON_DISCRIMINATIVE_MIN_DEGREE = 50

_DEGREE_SQL = """
WITH uncertain AS (
    SELECT candidate.source_entity_id AS left_entity_id,
           candidate.candidate_entity_id AS right_entity_id
    FROM entity_resolution_candidates candidate
    WHERE candidate.project_id = :project_id
      AND ((:tenant_id IS NULL AND candidate.tenant_id IS NULL)
           OR candidate.tenant_id = :tenant_id)
      AND candidate.entity_type_name = :entity_type_name
      AND candidate.action = :review_action
      AND candidate.evidence->>'outcome' = :insufficient_outcome
      AND candidate.source_entity_id IS NOT NULL
      AND candidate.candidate_entity_id IS NOT NULL
),
endpoints AS (
    SELECT left_entity_id AS entity_id FROM uncertain
    UNION ALL
    SELECT right_entity_id FROM uncertain
)
SELECT entity_id
FROM endpoints
GROUP BY entity_id
HAVING count(*) >= :min_degree
"""


def non_discriminative_min_degree(contract: EntityResolutionContract) -> int:
    """The degree at which a name stops being worth adjudicating pair-by-pair.

    Read from the contract so it is versioned and part of the adjudication
    policy, like every other knob that changes an outcome.
    """

    raw = (contract.metadata_json or {}).get(NON_DISCRIMINATIVE_MIN_DEGREE_KEY)
    if raw is None:
        return DEFAULT_NON_DISCRIMINATIVE_MIN_DEGREE
    try:
        degree = int(raw)
    except (TypeError, ValueError):
        # Unparseable policy is not a reason to kill a run, and not a reason to
        # silently spend on the judge either: fall back to the default.
        return DEFAULT_NON_DISCRIMINATIVE_MIN_DEGREE
    return max(0, degree)


def non_discriminative_entity_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type_name: str,
    min_degree: int,
) -> set[uuid.UUID]:
    """Entities already uncertain against ``min_degree`` or more others.

    Measured from this project's own review candidates, so it reflects what the
    adjudicator actually found rather than an assumption about the corpus.
    """

    if min_degree <= 0:
        return set()
    rows = session.execute(
        text(_DEGREE_SQL),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type_name": entity_type_name,
            "review_action": RESOLUTION_CANDIDATE_REVIEW,
            "insufficient_outcome": INSUFFICIENT_CONTEXT,
            "min_degree": min_degree,
        },
    ).all()
    return {row.entity_id for row in rows}


__all__ = [
    "DEFAULT_NON_DISCRIMINATIVE_MIN_DEGREE",
    "NON_DISCRIMINATIVE_MIN_DEGREE_KEY",
    "non_discriminative_entity_ids",
    "non_discriminative_min_degree",
]
