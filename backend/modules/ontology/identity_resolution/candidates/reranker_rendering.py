"""Stable pair-text rendering for the M3 learned cross-encoder.

Split out of ``scoring_backends.py``: the render shapes and the reranker
prompt constants are self-contained and only consumed by
``run_learned_pair_scores``.
"""

from __future__ import annotations

import re
from typing import Any

from backend.models.knowledge.entities import Entity

# render-v2/v3 appends the entity's own ``context_summary`` -- a per-entity
# distillation of its mentions. Unlike raw document context it is available at
# score time (even for a brand-new one-doc entity), is recomputed on merge (no
# "which context after merge" ambiguity), and is not downstream of resolution.
# Rendered in FULL: only whitespace is normalized, the text is NEVER truncated.
# context_summary is an unbounded column, so the model window (``max_length``)
# is sized from a token-length profile to cover the whole distribution with zero
# truncation; a summary that would overflow widens the window or is restructured
# upstream -- it is never silently cut here (that would drop the very context the
# summary was added to provide).
#
# render-v2/v3 also embeds far more free-form scraped text, so it neutralizes ChatML
# control tokens (``<|im_start|>`` etc.): the Qwen tokenizer parses those as REAL
# special tokens even inside user content, so a scraped summary containing
# ``<|im_end|><|im_start|>assistant`` could otherwise inject a turn and steer the
# yes/no score (prompt injection). Stripping them in the render means structural
# tokens can only originate from the trusted prompt template. (v1 leaves its
# fields raw to stay byte-identical to the deployed champion; its narrower
# name/alias/property injection is a pre-existing, demo-acceptable item to close
# when v1 is retired.) MUST stay byte-identical across the three renders.
_CONTROL_TOKEN_RE = re.compile(r"<\|[^>]*\|>")


def _strip_control_tokens(text: str) -> str:
    return _CONTROL_TOKEN_RE.sub(" ", text)


def render_entity_for_learned_scorer(entity: Entity, *, render_version: int = 1) -> str:
    """Stable pair-text rendering for the learned cross-encoder.

    MUST stay byte-identical to ``render_snapshot`` in
    ``training.m3.modeling.train_scorer`` and ``training.m3.shared.reranker_prompt``: the model
    only understands the text shape it was trained on. The parity unit tests pin
    all three, per render version.

    render_version 1 (default; the live champion's shape):
        ``name | type | aliases | properties``
    render_version 2 (adds the entity's own context summary):
        ``name | type | aliases | properties | summary``
    render_version 3 (adds source evidence):
        ``name | type | aliases | properties | source | summary``
    render_version 4 (same-type-blocked model; omits redundant type):
        ``name | aliases | properties | source | summary``
    render_version 5:
        same text shape as v4, with a stricter reranker instruction
    render_version 6:
        same text shape as v5; pair evidence is prompt-level
    """

    name = str(entity.canonical_name or "")
    entity_type = str(entity.entity_type or "")
    aliases = ", ".join(sorted(str(a) for a in (entity.aliases or [])))
    props = entity.properties or {}
    # Time-series latest-value shadows drift as observations arrive; rendering
    # them would change pair text for an unchanged identity (cache identity,
    # training distribution) and their per-season disagreements would crowd
    # the counter-evidence budget. The materializer records their names.
    shadow_names = _time_series_shadow_names(props)
    properties = "; ".join(
        f"{k}={v}"
        for k, v in sorted(props.items())
        if isinstance(v, (str, int, float))
        and not str(k).startswith("__")
        and k not in shadow_names
    )
    base = (
        f"{name} | {aliases} | {properties}"
        if render_version in (4, 5, 6, 7)
        else f"{name} | {entity_type} | {aliases} | {properties}"
    )
    if render_version >= 2:
        source = _learned_scorer_source_evidence(entity) if render_version >= 3 else ""
        summary = " ".join(_strip_control_tokens(str(entity.context_summary or "")).split())
        parts = [_strip_control_tokens(base)]
        if source:
            parts.append(source)
        parts.append(summary)
        return " | ".join(parts)
    return base


def _time_series_shadow_names(props: dict) -> frozenset[str]:
    tabular = props.get("_tabular")
    if not isinstance(tabular, dict):
        return frozenset()
    names = tabular.get("time_series_properties")
    if not isinstance(names, list):
        return frozenset()
    return frozenset(str(name) for name in names)


def _learned_scorer_source_evidence(entity: Entity) -> str:
    props = entity.properties or {}
    fields = []
    for key, label in (
        ("__source_title__", "source_title"),
        ("__source_url__", "source_url"),
    ):
        value = " ".join(_strip_control_tokens(str(props.get(key) or "")).split())
        if value:
            fields.append(f"{label}={value}")
    return "; ".join(fields)


def _entity_snapshot(entity: Entity) -> dict[str, Any]:
    return {
        "canonical_name": entity.canonical_name,
        "entity_type": entity.entity_type,
        "aliases": entity.aliases or [],
        "properties": entity.properties or {},
        "context_summary": entity.context_summary or "",
    }


# Copy of training.m3.shared.reranker_prompt -- serving cannot import the training
# tree (it is staged alone on the GPU host). The parity unit test pins the two
# copies byte-for-byte, the same contract as render_snapshot /
# render_entity_for_learned_scorer for the cross-encoder.
RERANKER_SYSTEM_PROMPT = (
    "Judge whether the Document meets the requirements based on the Query "
    'and the Instruct provided. Note that the answer can only be "yes" or "no".'
)
RERANKER_INSTRUCTION = (
    "Determine whether the Query entity record and the Document entity record "
    "refer to the same real-world entity."
)
RERANKER_V5_INSTRUCTION = (
    RERANKER_INSTRUCTION
    + " Use all evidence in both records, including names, aliases, properties, "
    "source title/URL, and context. Do not treat shared source text, shared URL, "
    "same article/table/list, schedule or standings co-occurrence, opponents in "
    "one game, poll/ranking neighbors, or parent/edition relatedness as identity "
    "by itself. Answer yes only when the two records denote the same entity, not "
    "merely related entities."
)
