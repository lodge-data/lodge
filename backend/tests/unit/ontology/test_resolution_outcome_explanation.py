"""A candidate's explanation names the backend that actually scored the pair."""

from __future__ import annotations

import pytest

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_builders import (
    _outcome_explanation,
)
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_HUMAN_REVIEW,
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    RESOLUTION_ENGINE_LLM_JUDGE,
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    DISTINCT,
    INSUFFICIENT_CONTEXT,
    SAME_ENTITY,
)

REVIEW = "review"


def test_unscored_pair_names_no_judge() -> None:
    # A contract with no adjudicator sends every pair to a person. The pair's
    # explanation must not claim a judge looked at it.
    explanation = _outcome_explanation(
        INSUFFICIENT_CONTEXT, RESOLUTION_ENGINE_HUMAN_REVIEW, action=REVIEW
    )
    assert explanation == "No adjudicator scored this pair; held for human review."
    assert "judge" not in explanation.lower()


@pytest.mark.parametrize(
    ("backend", "name"),
    [
        (RESOLUTION_ENGINE_LLM_JUDGE, "LLM judge"),
        (RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER, "M3 reranker"),
        (RESOLUTION_ENGINE_PROBABILISTIC_FS, "The binary FS scorer"),
        ("sql_deterministic", "The adjudicator"),
    ],
)
def test_scored_pair_names_its_backend(backend: str, name: str) -> None:
    assert _outcome_explanation(INSUFFICIENT_CONTEXT, backend, action=REVIEW) == (
        f"{name} had insufficient context; held for human review."
    )
    assert _outcome_explanation(SAME_ENTITY, backend, action=RESOLUTION_CANDIDATE_AUTO_MERGE) == (
        f"{name} ruled the pair the same entity; auto-merged."
    )
    assert _outcome_explanation(DISTINCT, backend, action=RESOLUTION_CANDIDATE_CANNOT_LINK) == (
        f"{name} ruled the pair distinct; recorded a protected non-match."
    )
