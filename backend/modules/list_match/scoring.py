"""Fellegi-Sunter scoring for the two-list matcher.

The statistics are Lodge's in-house binary FS scorer, the ``lodge-linkage``
package (``lodge_linkage``): discrete comparison levels per field, ``u``
estimated from random pairs, ``m`` fitted by EM (see ``fitting`` for why per
field family). The decision policy is the resolution lane's, at its default
0.99 / 0.01 thresholds: a pair is a match only above 0.99 with the names
agreeing, a non-match only below 0.01 and never when a name differs by a
typo at an agreeing location, and everything between is undecided. Two rules
differ from the lane's: a location field that disagrees by more than a typo
also keeps a pair from matching automatically, and only a typo, not an
abbreviated name (``lodge_linkage.comparisons.is_abbreviation``), keeps a name
disagreement out of the non-matches.

This module drives the primitives directly rather than through
``run_binary_fs_pair_scores`` because the matcher fits its model per field
family, reports each field's fitted weight as evidence, and estimates ``u``
from rows of both lists, not only the rows that survived blocking.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from lodge_linkage.comparisons import (
    LEVEL_CLOSE,
    LEVEL_DISAGREE,
    LEVEL_EXACT,
    LEVEL_MISSING,
    Comparison,
    compare_pair,
    is_spelling_variant,
)
from lodge_linkage.linker import (
    DEFAULT_MATCH_THRESHOLD,
    DEFAULT_NON_MATCH_THRESHOLD,
)
from lodge_linkage.model import FSModel, match_probability

from backend.modules.list_match.fitting import NAME_INDEX, fit_model
from backend.modules.list_match.normalize import FIELDS, MatchRecord

#: Comparison per mappable field. Names are CLOSE at a token overlap of 3/4
#: ("northwind supply co west" and "northwind supply west"). Lower, two
#: businesses sharing only their trade read as close: "summit auto parts" and
#: "eastgate auto parts" overlap 1/2, "union credit union" and "great credit
#: union" 2/3. EM decides what CLOSE is worth. Postal codes are identifiers.
COMPARISONS: tuple[Comparison, ...] = (
    Comparison("name", close_threshold=0.75, required=True, split_on_punctuation=True),
    Comparison("address", close_threshold=0.5, split_on_punctuation=True),
    Comparison("city", close_threshold=0.5),
    Comparison("postal_code", close_threshold=None),
)
if tuple(comparison.field for comparison in COMPARISONS) != FIELDS:
    raise RuntimeError("list_match COMPARISONS must follow normalize.FIELDS")

LEVEL_NAMES = {
    LEVEL_EXACT: "same",
    LEVEL_CLOSE: "similar",
    LEVEL_DISAGREE: "different",
    LEVEL_MISSING: "blank",
}

MATCH = "match"
NON_MATCH = "non_match"
UNDECIDED = "undecided"


@dataclass(frozen=True)
class FieldEvidence:
    field: str
    level: str
    #: log2(m / u) for this field's level, the FS match weight it contributes.
    #: Zero for a blank field, which carries no evidence.
    weight_bits: float


@dataclass(frozen=True)
class ScoredPair:
    left: int
    right: int
    probability: float
    verdict: str
    evidence: tuple[FieldEvidence, ...]
    #: Plain-language reason an undecided pair was not decided; else "".
    reason: str


def _evidence(vector: Sequence[int], model: FSModel) -> tuple[FieldEvidence, ...]:
    items: list[FieldEvidence] = []
    for index, (level, comparison) in enumerate(zip(vector, COMPARISONS)):
        weight = 0.0
        if level != LEVEL_MISSING:
            m_prob = max(model.m[index][level], 1e-6)
            u_prob = max(model.u[index][level], 1e-6)
            weight = round(math.log2(m_prob / u_prob), 2)
        items.append(FieldEvidence(comparison.field, LEVEL_NAMES[level], weight))
    return tuple(items)


def _undecided_reason(vector: Sequence[int], *, spelling_variant: bool) -> str:
    name, address, city, postal = vector
    present = [level for level in vector if level != LEVEL_MISSING]
    if spelling_variant:
        return "One name looks like a misspelling of the other."
    if len(present) <= 1:
        return "Only the names can be compared, which is not enough to decide."
    if name == LEVEL_EXACT and LEVEL_DISAGREE in (address, city, postal):
        return (
            "Same name, but the location disagrees: a second site, a move, or a different business."
        )
    if name == LEVEL_CLOSE:
        return (
            "The names overlap without being the same, which can be a rename, "
            "a division, or a different business."
        )
    if name == LEVEL_DISAGREE:
        return (
            "The location agrees but the names differ, which can be a trade name, "
            "a new owner, or a neighbour."
        )
    return "The fields that agree are common in these lists, so they are weak evidence either way."


_ADDRESS_INDEX = FIELDS.index("address")
_CITY_INDEX = FIELDS.index("city")
_POSTAL_INDEX = FIELDS.index("postal_code")


def _house_number(address: str) -> str:
    first = address.split(" ", 1)[0]
    return first if first[:1].isdigit() else ""


def _compare(left: dict[str, str], right: dict[str, str]) -> tuple[int, ...]:
    """The comparison vector, with two corrections to the generic levels.

    * Two addresses on one street with different house numbers are different
      addresses, however many words they share: "2256 lincoln avenue" and
      "7210 lincoln avenue" overlap 1/2 and would otherwise be CLOSE.
    * The city is blanked when both rows have a postal code. A postal code
      almost always fixes the city, so the two are not independent evidence,
      and counting both doubled the weight of "same town".
    """
    vector = list(compare_pair(left, right, COMPARISONS))
    if vector[_ADDRESS_INDEX] == LEVEL_CLOSE:
        left_number = _house_number(left["address"])
        right_number = _house_number(right["address"])
        if left_number and right_number and left_number != right_number:
            vector[_ADDRESS_INDEX] = LEVEL_DISAGREE
    if vector[_POSTAL_INDEX] != LEVEL_MISSING:
        vector[_CITY_INDEX] = LEVEL_MISSING
    return tuple(vector)


def _location_conflicts(left: dict[str, str], right: dict[str, str], vector: Sequence[int]) -> bool:
    """Whether a location field disagrees by more than a typo.

    Such a pair is never matched automatically, however strong the name: the
    same name at another address is a second site or a move as often as it
    is the same account.
    """
    return any(
        vector[index] == LEVEL_DISAGREE
        and not is_spelling_variant(left[FIELDS[index]], right[FIELDS[index]])
        for index in (_ADDRESS_INDEX, _CITY_INDEX, _POSTAL_INDEX)
    )


def score_pairs(
    left: Sequence[MatchRecord],
    right: Sequence[MatchRecord],
    pairs: set[tuple[int, int]],
) -> list[ScoredPair]:
    """Score every blocked pair and decide match, non-match or undecided."""
    ordered = sorted(pairs)
    snapshots_left = [record.snapshot() for record in left]
    snapshots_right = [record.snapshot() for record in right]
    vectors = [_compare(snapshots_left[a], snapshots_right[b]) for a, b in ordered]
    if not vectors:
        return []
    model = fit_model(vectors, [*snapshots_left, *snapshots_right], COMPARISONS)

    # Probability and evidence depend only on the vector, of which there are
    # a few dozen distinct values, so each is computed once.
    by_vector = {
        vector: (match_probability(vector, model), _evidence(vector, model))
        for vector in set(vectors)
    }
    scored: list[ScoredPair] = []
    for (a, b), vector in zip(ordered, vectors):
        probability, evidence = by_vector[vector]
        left_row, right_row = snapshots_left[a], snapshots_right[b]
        name_level = vector[NAME_INDEX]
        # The edit-distance checks below run only where they can change the verdict.
        if probability >= DEFAULT_MATCH_THRESHOLD and name_level in (LEVEL_EXACT, LEVEL_CLOSE):
            verdict = UNDECIDED if _location_conflicts(left_row, right_row, vector) else MATCH
            spelling_variant = False
        else:
            # A name within typo distance is not evidence of two businesses, so
            # it keeps the pair out of the non-matches, unless the location
            # conflicts: "ironwood" and "redwood" at different addresses are
            # two businesses.
            spelling_variant = (
                name_level == LEVEL_DISAGREE
                and is_spelling_variant(left_row["name"], right_row["name"])
                and not _location_conflicts(left_row, right_row, vector)
            )
            verdict = (
                UNDECIDED
                if probability > DEFAULT_NON_MATCH_THRESHOLD or spelling_variant
                else NON_MATCH
            )
        scored.append(
            ScoredPair(
                left=a,
                right=b,
                probability=round(probability, 4),
                verdict=verdict,
                evidence=evidence,
                reason=(
                    _undecided_reason(vector, spelling_variant=spelling_variant)
                    if verdict == UNDECIDED
                    else ""
                ),
            )
        )
    return scored


__all__ = [
    "MATCH",
    "NON_MATCH",
    "UNDECIDED",
    "ScoredPair",
    "score_pairs",
]
