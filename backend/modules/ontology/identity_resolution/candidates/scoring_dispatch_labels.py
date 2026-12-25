"""Backend-precedence + candidate ``source_kind`` labeling.

Split out of ``candidates.py``. Consumed by ``_score_and_classify_pairs``
(still in ``candidates.py``).
"""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_DETERMINISTIC_SQL,
    RESOLUTION_ENGINE_HUMAN_REVIEW,
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    RESOLUTION_ENGINE_LLM_JUDGE,
    RESOLUTION_ENGINE_PROBABILISTIC_FS,
)

_SCORING_BACKEND_PRECEDENCE = {
    RESOLUTION_ENGINE_DETERMINISTIC_SQL: -1,
    # The FS lane ranks strongest because it only ever reports pairs it was
    # confident about; a run that decided a pair there did not degrade, it
    # skipped a transformer it did not need.
    RESOLUTION_ENGINE_PROBABILISTIC_FS: 0,
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER: 0,
    # The LLM judge is the stand-in below the purpose-trained reranker, so a run
    # that fell back to the judge reads as a degradation in the worst-backend stat.
    RESOLUTION_ENGINE_LLM_JUDGE: 1,
    # Nothing scored the pair; a person decides it from the review queue.
    RESOLUTION_ENGINE_HUMAN_REVIEW: 2,
}


def _worst_scoring_backend(current: str, observed: str) -> str:
    """Run stats report the weakest backend any batch fell to, not the last."""

    if not current:
        return observed
    current_rank = _SCORING_BACKEND_PRECEDENCE.get(current, 3)
    observed_rank = _SCORING_BACKEND_PRECEDENCE.get(observed, 3)
    return observed if observed_rank > current_rank else current


# A candidate's source_kind is ``{backend}_{band}`` (e.g. ``llm_judge_auto``); the
# evidence dict keys are ``{backend}_score``. One backend->label map keeps both in
# sync so a new scoring backend is a single dict entry, not a sweep of branch sites.
_BACKEND_SOURCE_PREFIX = {
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER: "learned",
    RESOLUTION_ENGINE_LLM_JUDGE: "llm_judge",
    RESOLUTION_ENGINE_PROBABILISTIC_FS: "binary_fs",
    RESOLUTION_ENGINE_HUMAN_REVIEW: "human_review",
}


def _source_kind(scoring_backend: str, band: str) -> str:
    # scoring_backend is always a registered backend (learned, llm_judge, the
    # opt-in binary FS lane, or human_review), so index directly rather than
    # defaulting to a killed backend name.
    return f"{_BACKEND_SOURCE_PREFIX[scoring_backend]}_{band}"
