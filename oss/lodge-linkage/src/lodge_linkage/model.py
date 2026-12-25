"""Fellegi-Sunter estimation: fit agreement probabilities and score a vector.

Given comparison vectors, this module fits ``m`` (how often each level occurs
among matches) by expectation-maximization, with ``u`` (how often it occurs
among non-matches) measured from random record pairs, and turns a vector into
a match probability and a match weight. It knows nothing about thresholds or
verdicts; :mod:`lodge_linkage.linker` owns those.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from .comparisons import LEVEL_COUNT, LEVEL_MISSING, Comparison, Record, compare_pair

# Random pairs drawn to estimate ``u``. Large enough that a rare agreement level
# is still observed a few times, small enough to be free next to blocking.
U_SAMPLE_PAIRS = 5_000
# Below this many records, a "random" pair is not meaningfully different from a
# blocked one, so the sampled u would be contaminated by real matches. Fall back
# to the pessimistic prior instead of a u we cannot trust.
U_MIN_RECORDS = 25
# Fixed seed: two runs over the same corpus must reach the same verdicts. A
# scorer that drifts per invocation makes merges irreproducible.
U_SAMPLE_SEED = 20260820

# EM stops when no fitted probability moves more than this, or at the iteration
# cap, whichever comes first.
EM_MAX_ITERATIONS = 25
EM_TOLERANCE = 1e-4
# Keeps a level that never occurs from driving a weight to +/-infinity.
PROBABILITY_FLOOR = 1e-6

Probabilities = tuple[tuple[float, ...], ...]


@dataclass(frozen=True)
class FSModel:
    """Fitted agreement probabilities.

    ``m[i][level]`` is P(comparison i lands on ``level`` | the pair matches);
    ``u[i][level]`` the same given a non-match. ``lambda_`` is the fitted share
    of matching pairs among those scored.

    ``candidate_share`` is the fraction of all comparable pairs that blocking
    kept, set when u is the population u from random pairs. See
    :func:`non_match_likelihood` for why the posterior needs it.
    """

    m: Probabilities
    u: Probabilities
    lambda_: float
    candidate_share: float | None = None


def estimate_u_from_random_pairs(
    records: Sequence[Record],
    comparisons: Sequence[Comparison],
    *,
    sample_pairs: int = U_SAMPLE_PAIRS,
    seed: int = U_SAMPLE_SEED,
) -> Probabilities | None:
    """Estimate P(level | non-match) by sampling random pairs of records.

    This is the most important detail in the library, and fitting u from the
    candidate pairs instead is the classic way to get Fellegi-Sunter
    catastrophically wrong.

    Candidate pairs have already survived blocking, so they are hugely enriched
    for matches. On a tightly blocked roster nearly every candidate agrees on
    every field. EM handed only that set sees one cluster, concludes agreement
    is what matches look like, and returns p(match) near 1.0 for all of them.
    Measured on an all-agreeing candidate set: lambda 0.9982 and p 0.9982, so
    everything merges, including two different people who share a name.

    Random pairs are overwhelmingly non-matches, so they measure how much
    agreement is worth in this corpus. If a name is rare, agreeing on it is
    strong evidence. If everyone shares a name, agreeing on it is worth
    nothing, u is high, the match weight collapses toward zero, and the pairs
    stay undecided, which is the correct answer rather than a mass merge.

    Returns ``None`` when the population is too small for a random pair to mean
    anything. The caller then keeps the pessimistic prior.
    """
    if len(records) < U_MIN_RECORDS:
        return None
    rng = random.Random(seed)
    width = len(comparisons)
    counts = [[0.0] * LEVEL_COUNT for _ in range(width)]
    # Per field: a pair blank on a field says nothing about that field's u.
    observed = [0.0] * width
    drawn = 0
    for _ in range(sample_pairs):
        left = rng.randrange(len(records))
        right = rng.randrange(len(records))
        if left == right:
            continue
        vector = compare_pair(records[left], records[right], comparisons)
        for index, level in enumerate(vector):
            if level == LEVEL_MISSING:
                continue
            counts[index][level] += 1.0
            observed[index] += 1.0
        drawn += 1
    if not drawn:
        return None
    prior = initial_model(width).u
    return tuple(
        tuple(_smoothed_share(count, observed[index]) for count in field_counts)
        # A field no sampled pair had on both sides keeps the prior. It will
        # be missing on the scored pairs too, where it carries no weight.
        if observed[index]
        else prior[index]
        for index, field_counts in enumerate(counts)
    )


def _smoothed_share(count: float, observed: float) -> float:
    """Add-half (Jeffreys) estimate of one level's share among ``observed`` pairs.

    A level no sampled pair landed on is not impossible; it is rarer than the
    sample can resolve. Flooring it at a tiny constant claims near-certainty
    instead: on FEBRL4, date of birth never agreed in 5,000 random pairs, u for
    agreement fell to 1e-6, every blocked non-match sharing a birthday looked
    impossible as a non-match, and EM slid lambda to 1.0 and called all
    185,046 candidates matches. Half a pseudo-count puts an unseen level near
    1 / (2n), which is conservative: it understates rare agreement, so a pair
    lands in the undecided middle rather than in the match tail.
    """
    return (count + 0.5) / (observed + 0.5 * LEVEL_COUNT)


def initial_model(width: int) -> FSModel:
    """Seed EM with the standard asymmetry: matches usually agree, non-matches
    usually do not. EM is sensitive to its start, and seeding it symmetrically
    lets the two classes swap labels."""
    m = tuple((0.85, 0.10, 0.05) for _ in range(width))
    u = tuple((0.05, 0.15, 0.80) for _ in range(width))
    return FSModel(m=m, u=u, lambda_=0.1)


def _vector_likelihood(vector: Sequence[int], probs: Sequence[Sequence[float]]) -> float:
    likelihood = 1.0
    for index, level in enumerate(vector):
        if level == LEVEL_MISSING:
            continue
        likelihood *= max(probs[index][level], PROBABILITY_FLOOR)
    return likelihood


def match_likelihood(vector: Sequence[int], model: FSModel) -> float:
    """P(vector, match | candidate), up to a constant shared by every pair."""
    return model.lambda_ * _vector_likelihood(vector, model.m)


def non_match_likelihood(vector: Sequence[int], model: FSModel) -> float:
    """P(vector, non-match | candidate), up to the same constant.

    The scored pairs survived blocking, and blocking is itself a condition on
    agreement. A random non-match becomes a candidate only with probability
    u(B), the share of non-match pairs blocking keeps, so among candidates a
    non-match vector has probability u(v) / u(B), not the population u(v).
    Dropping u(B) inflates every pair's match odds by 1 / u(B), about nine bits
    on a typical corpus: a corpus blocked on date of birth fills the candidates
    with strangers who share a birthday, each looks impossible as a non-match,
    and EM drags them all into the match class.

    With u(B) = (1 - lambda) * candidate_share, the (1 - lambda) cancels and
    the non-match term is u(v) / candidate_share. Without a population u (no
    ``candidate_share``) this is the classical (1 - lambda) * u(v).
    """
    likelihood = _vector_likelihood(vector, model.u)
    if model.candidate_share is not None:
        return likelihood / model.candidate_share
    return (1.0 - model.lambda_) * likelihood


def _level_shares(counts: Sequence[float], *, fallback: Sequence[float]) -> tuple[float, ...]:
    """Responsibility-weighted level shares for one field, floored.

    m is floored, not add-half smoothed like the random-pair u. A smoothed m
    from a small fitting set makes a disagreement weak evidence: on a
    two-list sample it moved 846 true non-matches into the undecided band to
    rescue one true match, and when EM also fits u it lets one agreeing pair
    run away to a match.
    """
    mass = sum(counts)
    if mass <= 0:
        return tuple(fallback)
    return tuple(max(count / mass, PROBABILITY_FLOOR) for count in counts)


def fit_em(
    vectors: Sequence[Sequence[int]],
    width: int,
    *,
    max_iterations: int = EM_MAX_ITERATIONS,
    u_fixed: Sequence[Sequence[float]] | None = None,
    candidate_share: float | None = None,
) -> FSModel:
    """Fit m/u probabilities by expectation-maximization over the scored pairs.

    Unsupervised on purpose: it runs without labelled pairs for the corpus in
    front of it. The pairs handed here already survived blocking, so the
    mixture is "duplicates vs near-misses that shared a blocking key", not
    "duplicates vs all possible pairs", which is why ``lambda_`` fits far above
    the base rate of a full cross-product.

    Pass ``u_fixed`` (from :func:`estimate_u_from_random_pairs`) to hold u at
    its corpus value and fit only m and lambda, and ``candidate_share`` (the
    scored pairs as a fraction of all comparable pairs) so the posterior
    accounts for what blocking already selected. ``candidate_share`` without
    ``u_fixed`` is refused: it only means something next to a population u.
    """
    if candidate_share is not None:
        if u_fixed is None:
            raise ValueError("candidate_share needs u_fixed, the population u from random pairs")
        if not 0.0 < candidate_share <= 1.0:
            raise ValueError(f"candidate_share must be in (0, 1]; got {candidate_share}")
    model = initial_model(width)
    if u_fixed is not None:
        model = FSModel(
            m=model.m,
            u=tuple(tuple(row) for row in u_fixed),
            lambda_=model.lambda_,
            candidate_share=candidate_share,
        )
    if not vectors:
        return model

    # Levels are discrete, so a corpus of any size lands on a few hundred
    # distinct vectors at most. Iterating over those, weighted by how many
    # pairs share each, gives the same fit for a fraction of the work.
    vector_counts = Counter(tuple(vector) for vector in vectors)
    total_pairs = len(vectors)
    for _iteration in range(max_iterations):
        # E step: posterior probability that each distinct vector is a match.
        responsibilities = {vector: match_probability(vector, model) for vector in vector_counts}

        # M step: re-estimate each level's probability as the responsibility-
        # weighted share of pairs landing on it, over the pairs that have the
        # field on both sides. A field missing on every pair keeps its value.
        # With ``u_fixed``, u came from random pairs and is ground truth for
        # this corpus: re-fitting it from the blocked set would put the
        # enrichment bias straight back in, so only m and lambda move.
        new_m: list[tuple[float, ...]] = []
        new_u: list[tuple[float, ...]] = []
        for index in range(width):
            m_counts = [0.0] * LEVEL_COUNT
            u_counts = [0.0] * LEVEL_COUNT
            for vector, count in vector_counts.items():
                level = vector[index]
                if level == LEVEL_MISSING:
                    continue
                responsibility = responsibilities[vector]
                m_counts[level] += count * responsibility
                u_counts[level] += count * (1.0 - responsibility)
            new_m.append(_level_shares(m_counts, fallback=model.m[index]))
            new_u.append(
                model.u[index]
                if u_fixed is not None
                else _level_shares(u_counts, fallback=model.u[index])
            )
        match_mass = sum(
            count * responsibilities[vector] for vector, count in vector_counts.items()
        )
        new_lambda = match_mass / total_pairs

        shift = max(
            max(
                abs(a - b)
                for row_a, row_b in zip(new_m, model.m, strict=True)
                for a, b in zip(row_a, row_b, strict=True)
            ),
            max(
                abs(a - b)
                for row_a, row_b in zip(new_u, model.u, strict=True)
                for a, b in zip(row_a, row_b, strict=True)
            ),
        )
        model = FSModel(
            m=tuple(new_m), u=tuple(new_u), lambda_=new_lambda, candidate_share=candidate_share
        )
        if shift < EM_TOLERANCE:
            break
    return model


def match_probability(vector: Sequence[int], model: FSModel) -> float:
    """Posterior probability that this comparison vector is a match."""
    match = match_likelihood(vector, model)
    total = match + non_match_likelihood(vector, model)
    if total <= 0:
        return 0.0
    return match / total


def match_weight_bits(vector: Sequence[int], model: FSModel) -> float:
    """The Fellegi-Sunter match weight in bits, the classical audit quantity.

    The linker decides on the probability, not on this."""
    total = 0.0
    for index, level in enumerate(vector):
        if level == LEVEL_MISSING:
            continue
        m_prob = max(model.m[index][level], PROBABILITY_FLOOR)
        u_prob = max(model.u[index][level], PROBABILITY_FLOOR)
        total += math.log2(m_prob / u_prob)
    return total


__all__ = [
    "FSModel",
    "Probabilities",
    "U_MIN_RECORDS",
    "U_SAMPLE_PAIRS",
    "U_SAMPLE_SEED",
    "estimate_u_from_random_pairs",
    "fit_em",
    "initial_model",
    "match_likelihood",
    "match_probability",
    "match_weight_bits",
    "non_match_likelihood",
]
