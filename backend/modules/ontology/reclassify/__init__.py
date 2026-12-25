"""Project-agnostic, DAG-driven entity reclassification.

The normal-path, definition-driven generalization of a hardcoded single-project
re-typer script: classify entities into the most specific subtype of any
project's type DAG using the operator's own type names + aliases (+ description),
never domain-specific keywords.
"""

from __future__ import annotations

from backend.modules.ontology.reclassify.matching import (
    OUTCOME_AMBIGUOUS,
    OUTCOME_CLASSIFIED,
    OUTCOME_STAYED,
    SIGNAL_ALIAS,
    SIGNAL_EMBEDDING,
    SIGNAL_EXACT,
    Classification,
    SubtypeCandidate,
    classify_entity,
)
from backend.modules.ontology.reclassify.service import (
    KEY_RECLASSIFIED_BY,
    KEY_RECLASSIFIED_FROM,
    KEY_RECLASSIFIED_PARENT,
    KEY_RECLASSIFIED_SIGNAL,
    MARKER_KEYS,
    RECLASSIFY_MARKER,
    Ambiguous,
    Change,
    ReclassifyPlan,
    Skip,
    build_down_plan,
    build_forward_plan,
    gather_subtypes,
    reclassify,
)

__all__ = [
    "KEY_RECLASSIFIED_BY",
    "KEY_RECLASSIFIED_FROM",
    "KEY_RECLASSIFIED_PARENT",
    "KEY_RECLASSIFIED_SIGNAL",
    "MARKER_KEYS",
    "OUTCOME_AMBIGUOUS",
    "OUTCOME_CLASSIFIED",
    "OUTCOME_STAYED",
    "RECLASSIFY_MARKER",
    "SIGNAL_ALIAS",
    "SIGNAL_EMBEDDING",
    "SIGNAL_EXACT",
    "Ambiguous",
    "Change",
    "Classification",
    "ReclassifyPlan",
    "Skip",
    "SubtypeCandidate",
    "build_down_plan",
    "build_forward_plan",
    "classify_entity",
    "gather_subtypes",
    "reclassify",
]
