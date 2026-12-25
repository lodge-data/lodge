"""Definition-driven, project-agnostic subtype classifier.

This is the general, normal-path replacement for the hardcoded name-keyword
rules of a single-project re-typer script. Instead of regex keywords baked into
a script, the classification signal comes entirely from the OPERATOR's type
definitions: each candidate subtype's ``name`` + ``type_aliases`` (surface
strings) and ``description`` (embedding signal). Nothing in this module knows
about any specific domain vocabulary.

It reuses the vocabulary-resolution machinery rather than reinventing it:

  * ``normalize_surface`` (the same normalizer ``resolve_entity_type_surface``
    uses) tokenizes both the entity name and each subtype surface, so an exact
    hit here is the same notion of "exact" the vocabulary layer resolves on.
  * name-exact outranks alias-exact, mirroring ``resolve_entity_type_surface``'s
    scoring (name 1.0 above alias 0.96).
  * the embedding tier is literally the vocabulary layer's semantic fallback:
    the same ``TypeEmbeddingContext`` (same encoder + per-pass cache),
    ``render_entity_type_for_embedding`` rendering, ``best_match`` search, and
    ``entity_threshold`` gate. The cosine is an INTERNAL gate only; it is never
    returned to the caller (project rule: categorical outcomes, no scores).

Tiers, in order (first that fires wins):

  1. EXACT  -- the subtype's ``name`` (signal ``exact``) or one of its
     ``type_aliases`` (signal ``alias``) appears as a contiguous whole-token
     phrase in the entity's classification surface. Whole-token so an alias
     "firm" matches "Acme Law Firm" but not "Affirmation".
  2. EMBEDDING -- no surface matched, but the entity name embeds within the
     ``entity_threshold`` cosine of a subtype's rendered definition
     (signal ``embedding``). Consulted only when the exact tier is empty.
  3. otherwise the entity STAYS its current type (no guess).

Tie-break (explicit, documented, no domain guessing) when more than one subtype
matches in the exact tier:

  * DEEPER DAG node beats shallower (classify into the most specific subtype).
  * at equal depth, name-exact beats alias-exact.
  * at equal depth AND equal signal tier with two or more distinct subtypes,
    the result is AMBIGUOUS -- the entity stays put and is flagged, never
    guessed. (The embedding tier yields a single ``best_match`` winner, so it
    cannot itself produce an ambiguity.)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from backend.modules.ontology.vocabulary_resolution.service import normalize_surface
from backend.modules.ontology.vocabulary_resolution.type_embeddings import (
    EMBEDDING_MATCH_REASON,
    TypeEmbeddingContext,
    render_entity_type_for_embedding,
)

# Categorical match signals surfaced to the operator (never a numeric score).
SIGNAL_EXACT = "exact"  # whole-token match on the subtype's own name
SIGNAL_ALIAS = "alias"  # whole-token match on one of the subtype's aliases
SIGNAL_EMBEDDING = EMBEDDING_MATCH_REASON  # semantic (encoder) match; "embedding"

# Categorical per-entity outcomes.
OUTCOME_CLASSIFIED = "classified"
OUTCOME_STAYED = "stayed"
OUTCOME_AMBIGUOUS = "ambiguous"

# name-exact (0) outranks alias-exact (1) at equal DAG depth, mirroring the
# vocabulary layer's name(1.0) > alias(0.96) ordering.
_SIGNAL_RANK = {SIGNAL_EXACT: 0, SIGNAL_ALIAS: 1}


@dataclass(frozen=True)
class SubtypeCandidate:
    """One candidate subtype, projected from an ``EntityTypeDefinition`` row.

    ``depth`` is the DAG distance from the scanned parent (its direct children
    are depth 1, grandchildren depth 2, ...); it drives the "deeper beats
    shallower" tie-break so the most specific subtype wins.
    """

    name: str
    display_name: str | None = None
    description: str | None = None
    aliases: tuple[str, ...] = ()
    depth: int = 1


@dataclass(frozen=True)
class Classification:
    """The categorical result of classifying one entity against subtypes."""

    outcome: str  # OUTCOME_CLASSIFIED | OUTCOME_STAYED | OUTCOME_AMBIGUOUS
    subtype: str | None = None  # set iff classified
    signal: str | None = None  # SIGNAL_* iff classified
    ambiguous_between: tuple[str, ...] = ()  # set iff ambiguous


def _tokens(text: str) -> list[str]:
    """Whole-token decomposition using the vocabulary layer's normalizer."""

    return [tok for tok in normalize_surface(text).split("_") if tok]


def _phrase_in(phrase: list[str], doc: list[str]) -> bool:
    """True when ``phrase`` occurs as a contiguous whole-token run in ``doc``."""

    width = len(phrase)
    if width == 0 or width > len(doc):
        return False
    for start in range(len(doc) - width + 1):
        if doc[start : start + width] == phrase:
            return True
    return False


def _exact_signal(candidate: SubtypeCandidate, doc: list[str]) -> str | None:
    """Strongest exact signal for one subtype over the entity token doc.

    Returns ``SIGNAL_EXACT`` when the subtype's own name matches, else
    ``SIGNAL_ALIAS`` when any alias matches, else ``None``.
    """

    if _phrase_in(_tokens(candidate.name), doc):
        return SIGNAL_EXACT
    for alias in candidate.aliases:
        if alias and _phrase_in(_tokens(alias), doc):
            return SIGNAL_ALIAS
    return None


def classify_entity(
    name: str,
    subtypes: Sequence[SubtypeCandidate],
    *,
    embedding: TypeEmbeddingContext | None = None,
) -> Classification:
    """Classify one entity name into the most specific matching subtype.

    ``embedding`` is the optional semantic fallback; when ``None`` (no encoder
    configured, or the tests' exact-only mode) only the exact tier runs, so the
    classifier is fully deterministic and testable without a live encoder.
    """

    doc = _tokens(name or "")

    # Tier 1: exact whole-token name/alias containment.
    exact: list[tuple[SubtypeCandidate, str]] = []
    if doc:
        for candidate in subtypes:
            signal = _exact_signal(candidate, doc)
            if signal is not None:
                exact.append((candidate, signal))
    if exact:
        max_depth = max(candidate.depth for candidate, _ in exact)
        deepest = [(c, s) for c, s in exact if c.depth == max_depth]
        best_rank = min(_SIGNAL_RANK[s] for _, s in deepest)
        finalists = [(c, s) for c, s in deepest if _SIGNAL_RANK[s] == best_rank]
        distinct = {c.name for c, _ in finalists}
        if len(distinct) == 1:
            candidate, signal = finalists[0]
            return Classification(
                outcome=OUTCOME_CLASSIFIED, subtype=candidate.name, signal=signal
            )
        return Classification(
            outcome=OUTCOME_AMBIGUOUS, ambiguous_between=tuple(sorted(distinct))
        )

    # Tier 2: semantic embedding fallback -- the same encoder/cache and
    # ``entity_threshold`` gate ``resolve_entity_type_surface`` uses. Only
    # reached when no surface matched.
    if embedding is not None and subtypes and (name or "").strip():
        rendered_by_name = {
            candidate.name: render_entity_type_for_embedding(
                name=candidate.name,
                display_name=candidate.display_name,
                description=candidate.description,
                aliases=list(candidate.aliases),
            )
            for candidate in subtypes
        }
        match = embedding.best_match(
            raw_surface=name,
            rendered_by_name=rendered_by_name,
            threshold=embedding.entity_threshold,
        )
        if match is not None:
            matched_name, _cosine = match  # cosine is an INTERNAL gate only
            return Classification(
                outcome=OUTCOME_CLASSIFIED, subtype=matched_name, signal=SIGNAL_EMBEDDING
            )

    return Classification(outcome=OUTCOME_STAYED)


__all__ = [
    "OUTCOME_AMBIGUOUS",
    "OUTCOME_CLASSIFIED",
    "OUTCOME_STAYED",
    "SIGNAL_ALIAS",
    "SIGNAL_EMBEDDING",
    "SIGNAL_EXACT",
    "Classification",
    "SubtypeCandidate",
    "classify_entity",
]
