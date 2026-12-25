"""Fit the Fellegi-Sunter model for two lists, one field family at a time.

Fitting every ``m`` in one EM pass over the blocked pairs fails on customer
lists. Blocking keeps each row's nearest neighbours, and in a list of
customers concentrated in a few towns those neighbours mostly share a city
and a postal code. EM then takes "same town, different name" as what a match
looks like, and confident matches turn out to be neighbours. Measured on the
sample lists that ship with the tool: 1,131 false matches out of 1,721.

The fix is Splink's: estimate a field's ``m`` only from pairs selected by
OTHER fields, with the selecting fields masked so EM cannot read them.

* Location ``m`` (address, city, postal code) comes from pairs whose names are
  identical, nearly all of them the same customer.
* Name ``m`` comes from pairs whose locations agree strongly (the same street
  address, or two of address, city and postal code exactly).

``u`` is sampled from random rows of both lists, as the resolution lane does.
With ``m`` and ``u`` fixed, EM fits only the share of blocked pairs that
match. A session with too few pairs keeps the in-house scorer's prior ``m``.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence

from lodge_linkage.comparisons import (
    LEVEL_CLOSE,
    LEVEL_EXACT,
    LEVEL_MISSING,
    Comparison,
)
from lodge_linkage.model import (
    FSModel,
    estimate_u_from_random_pairs,
    fit_em,
    match_probability,
)

#: Index of the name comparison; every other comparison is a location field.
NAME_INDEX = 0
#: Fewest selected pairs an m-estimation session needs to replace the prior.
MIN_SESSION_PAIRS = 30
_LAMBDA_ITERATIONS = 50
_LAMBDA_TOLERANCE = 1e-6

Vector = tuple[int, ...]


def _names_identical(vector: Vector) -> bool:
    return vector[NAME_INDEX] == LEVEL_EXACT


def _location_agrees(vector: Vector) -> bool:
    location = vector[NAME_INDEX + 1 :]
    address = location[0]
    return address == LEVEL_EXACT or (
        sum(1 for level in location if level == LEVEL_EXACT) >= 2
        and address in (LEVEL_EXACT, LEVEL_CLOSE, LEVEL_MISSING)
    )


def _session_m(
    vectors: Sequence[Vector],
    *,
    select: Callable[[Vector], bool],
    masked: Sequence[int],
    u: Sequence[Sequence[float]],
) -> tuple[tuple[float, ...], ...] | None:
    """EM ``m`` over the pairs ``select`` keeps, with ``masked`` fields hidden."""
    hidden = set(masked)
    subset = [
        tuple(LEVEL_MISSING if index in hidden else level for index, level in enumerate(vector))
        for vector in vectors
        if select(vector)
    ]
    if len(subset) < MIN_SESSION_PAIRS:
        return None
    return fit_em(subset, width=len(u), u_fixed=u).m


def _fit_lambda(
    vectors: Sequence[Vector], m: Sequence[Sequence[float]], u: Sequence[Sequence[float]]
) -> float:
    """EM for the match share alone, ``m`` and ``u`` held fixed.

    A pair's match probability depends only on its vector, and four fields
    give at most a few dozen distinct vectors, so each iteration sums over
    the distinct vectors weighted by their counts instead of over every pair.
    """
    counts = Counter(vectors)
    total = len(vectors)
    model = FSModel(m=tuple(tuple(row) for row in m), u=tuple(tuple(row) for row in u), lambda_=0.1)
    for _ in range(_LAMBDA_ITERATIONS):
        updated = (
            sum(count * match_probability(vector, model) for vector, count in counts.items())
            / total
        )
        shift = abs(updated - model.lambda_)
        model = FSModel(m=model.m, u=model.u, lambda_=min(max(updated, 1e-6), 1 - 1e-6))
        if shift < _LAMBDA_TOLERANCE:
            break
    return model.lambda_


def fit_model(
    vectors: Sequence[Vector],
    snapshots: Sequence[dict[str, str]],
    comparisons: Sequence[Comparison],
) -> FSModel:
    """The model the pairs are scored with. ``vectors`` must be non-empty."""
    width = len(comparisons)
    prior = fit_em([], width=width)
    u = estimate_u_from_random_pairs(snapshots, comparisons) or prior.u
    location = list(range(NAME_INDEX + 1, width))
    location_m = _session_m(vectors, select=_names_identical, masked=[NAME_INDEX], u=u)
    name_m = _session_m(vectors, select=_location_agrees, masked=location, u=u)
    m = [
        ((name_m if index == NAME_INDEX else location_m) or prior.m)[index]
        for index in range(width)
    ]
    return FSModel(m=tuple(m), u=tuple(u), lambda_=_fit_lambda(vectors, m, u))


__all__ = ["NAME_INDEX", "fit_model"]
