"""Tail-only decisions: call the confident pairs, leave the middle undecided.

A Fellegi-Sunter probability is only trustworthy at the extremes. A pair at
0.999 agrees on rare values across every field, and a pair at 0.001 disagrees
on all of them. A pair at 0.6 is the model saying it does not know, and turning
that into a verdict is how probabilistic linkers merge two different people or
split one person in two.

So :func:`link` returns three outcomes, not two. ``MATCH`` and ``NON_MATCH``
are reserved for the tails, and everything between is ``UNDECIDED``: a pair to
hand to a stronger model, a reviewer, or a rule the caller trusts. The
thresholds default to 0.99 and 0.01, and :class:`Thresholds` refuses a band
narrower than :data:`MIN_UNCERTAIN_BAND`, so the middle cannot be configured
away by accident.

Three more guards keep a confident-looking probability from deciding a pair it
should not:

* A ``required`` comparison must agree (EXACT or CLOSE) for a ``MATCH``,
  however high the probability.
* A ``distinct_on_mismatch`` comparison that disagrees makes the pair a
  ``NON_MATCH`` even from the middle band.
* A disagreement that is only a spelling variant or an abbreviated form never
  yields ``NON_MATCH``; the vector cannot tell a typo or "Univ." from a
  different value, so the pair is left undecided.
* A pair with no disagreeing field at all never yields ``NON_MATCH``. A low
  probability there only says shared values are common in this corpus, which
  is a reason to look harder, not evidence that the records differ.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Generic, TypeVar

from .comparisons import (
    LEVEL_DISAGREE,
    Comparison,
    Record,
    compare_pair,
    distinct_by_mismatch,
    near_miss_comparison,
    required_fields_agree,
)
from .model import (
    FSModel,
    estimate_u_from_random_pairs,
    fit_em,
    match_probability,
    match_weight_bits,
)

MATCH = "match"
NON_MATCH = "non_match"
UNDECIDED = "undecided"

DEFAULT_MATCH_THRESHOLD = 0.99
DEFAULT_NON_MATCH_THRESHOLD = 0.01
# The uncertain band is the safety mechanism. ``match > non_match`` alone would
# permit 0.51/0.49, a coin flip with no band at all, so the band must stay wide.
MIN_UNCERTAIN_BAND = 0.5

K = TypeVar("K", bound=Hashable)


@dataclass(frozen=True)
class Thresholds:
    """Probability cut-offs for the two tails."""

    match: float = DEFAULT_MATCH_THRESHOLD
    non_match: float = DEFAULT_NON_MATCH_THRESHOLD

    def __post_init__(self) -> None:
        if not 0.0 < self.non_match < self.match < 1.0:
            raise ValueError(
                "thresholds need 0 < non_match < match < 1; "
                f"got non_match={self.non_match} and match={self.match}"
            )
        if self.match - self.non_match < MIN_UNCERTAIN_BAND:
            raise ValueError(
                f"thresholds need an uncertain band of at least {MIN_UNCERTAIN_BAND}; "
                f"got {self.match - self.non_match:.3f}"
            )


@dataclass(frozen=True)
class Decision(Generic[K]):
    """The verdict for one pair, with everything needed to audit it.

    ``mismatch_field`` names the ``distinct_on_mismatch`` comparison that made
    a ``NON_MATCH``, when one did. ``near_miss_field`` names the field whose
    disagreement was only a typo or an abbreviation and so kept the pair
    ``UNDECIDED``, when one did.
    """

    left: K
    right: K
    outcome: str
    probability: float
    weight_bits: float
    vector: tuple[int, ...]
    mismatch_field: str | None = None
    near_miss_field: str | None = None


@dataclass(frozen=True)
class LinkResult(Generic[K]):
    """Every pair's decision, plus the fitted model behind them.

    ``u_from_random_pairs`` is False when there were too few records to sample
    non-matches and u stayed at the pessimistic prior.
    """

    decisions: tuple[Decision[K], ...]
    model: FSModel
    u_from_random_pairs: bool

    def by_outcome(self, outcome: str) -> tuple[Decision[K], ...]:
        return tuple(decision for decision in self.decisions if decision.outcome == outcome)

    @property
    def matches(self) -> tuple[Decision[K], ...]:
        return self.by_outcome(MATCH)

    @property
    def non_matches(self) -> tuple[Decision[K], ...]:
        return self.by_outcome(NON_MATCH)

    @property
    def undecided(self) -> tuple[Decision[K], ...]:
        return self.by_outcome(UNDECIDED)


def decide(
    left: Record,
    right: Record,
    vector: Sequence[int],
    probability: float,
    comparisons: Sequence[Comparison],
    thresholds: Thresholds,
) -> tuple[str, Comparison | None, Comparison | None]:
    """Turn one scored pair into ``(outcome, mismatch, near_miss)``."""
    if probability >= thresholds.match and required_fields_agree(vector, comparisons):
        return MATCH, None, None
    mismatch = distinct_by_mismatch(vector, comparisons)
    if mismatch is None and probability > thresholds.non_match:
        return UNDECIDED, None, None
    if LEVEL_DISAGREE not in vector:
        return UNDECIDED, None, None
    # A DISAGREE that is only a typo or an abbreviation is not evidence the
    # two are different: the vector reads "Alex Dorviger"/"Alex Dorvinger" or
    # "Wofford"/"Wofford College" exactly as it reads two unrelated names, so
    # the pair cannot be ruled out.
    near_miss = near_miss_comparison(left, right, vector, comparisons)
    if near_miss is not None:
        return UNDECIDED, None, near_miss
    return NON_MATCH, mismatch, None


def link(
    records: Mapping[K, Record],
    pairs: Iterable[tuple[K, K]],
    comparisons: Sequence[Comparison],
    thresholds: Thresholds | None = None,
    *,
    comparable_pairs: int | None = None,
) -> LinkResult[K]:
    """Fit a Fellegi-Sunter model over ``pairs`` and decide each one.

    ``records`` is the population u is sampled from, in iteration order (the
    sample is seeded, so the same input always yields the same verdicts).
    Pass every record you have, not only those that appear in ``pairs``: the
    more of the corpus u sees, the better it measures what agreement is worth.
    ``pairs`` are the blocked candidates (see :mod:`lodge_linkage.blocking`).
    Decisions come back in the order the pairs were given.

    ``comparable_pairs`` is how many pairs blocking chose ``pairs`` from. It
    defaults to every pair of ``records``, which is right for deduplication.
    For linkage between two sources of sizes a and b, pass ``a * b``.
    """
    thresholds = thresholds or Thresholds()
    if not comparisons:
        raise ValueError("link needs at least one comparison")
    ordered = list(pairs)
    for left_key, right_key in ordered:
        for key in (left_key, right_key):
            if key not in records:
                raise KeyError(f"pair references a record that is not in records: {key!r}")
    if comparable_pairs is None:
        comparable_pairs = len(records) * (len(records) - 1) // 2
    if ordered and comparable_pairs < len(ordered):
        raise ValueError(
            f"comparable_pairs={comparable_pairs} is fewer than the {len(ordered)} pairs given"
        )
    vectors = [compare_pair(records[a], records[b], comparisons) for a, b in ordered]

    u_fixed = estimate_u_from_random_pairs(list(records.values()), comparisons)
    model = fit_em(
        vectors,
        width=len(comparisons),
        u_fixed=u_fixed,
        # Only a population u can be conditioned on blocking; without one the
        # prior u is a guess and the classical posterior stands.
        candidate_share=len(ordered) / comparable_pairs if u_fixed and ordered else None,
    )

    # Probability and weight depend only on the vector, and pairs share few.
    scores = {
        vector: (match_probability(vector, model), match_weight_bits(vector, model))
        for vector in set(vectors)
    }
    decisions: list[Decision[K]] = []
    for (left_key, right_key), vector in zip(ordered, vectors, strict=True):
        probability, weight_bits = scores[vector]
        outcome, mismatch, near_miss = decide(
            records[left_key], records[right_key], vector, probability, comparisons, thresholds
        )
        decisions.append(
            Decision(
                left=left_key,
                right=right_key,
                outcome=outcome,
                probability=probability,
                weight_bits=weight_bits,
                vector=vector,
                mismatch_field=mismatch.field if mismatch else None,
                near_miss_field=near_miss.field if near_miss else None,
            )
        )
    return LinkResult(
        decisions=tuple(decisions), model=model, u_from_random_pairs=u_fixed is not None
    )


__all__ = [
    "DEFAULT_MATCH_THRESHOLD",
    "DEFAULT_NON_MATCH_THRESHOLD",
    "MATCH",
    "MIN_UNCERTAIN_BAND",
    "NON_MATCH",
    "UNDECIDED",
    "Decision",
    "LinkResult",
    "Thresholds",
    "decide",
    "link",
]
