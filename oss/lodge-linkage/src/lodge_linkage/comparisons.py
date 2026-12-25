"""Comparison levels: turn one pair of records into a discrete vector.

Each configured field lands on one of three levels (exact, close, disagree), or
on MISSING when either record leaves it blank. The vector is what the
Fellegi-Sunter model scores.

The module also answers the one question the vector cannot: whether a field the
vector calls DISAGREE is really a different value or the same value with a typo
in it. Token-set Jaccard is the CLOSE-level measure, and it is the right one
for reordered names, but it is blind to spelling. "Alex Dorviger" and
"Alex Dorvinger" share one token of three, score 0.33, and land on DISAGREE
exactly like two unrelated names. It is just as blind to abbreviation:
"Illinois State Univ." and "Illinois State University" share two tokens of
four, and "Wofford" and "Wofford College" one of two, so a shortened name reads
as a different one too. :func:`near_miss_comparison` is the check the linker
runs before it calls a pair a non-match.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# Comparison levels, most-agreeing first. Level 0 is exact agreement.
LEVEL_EXACT = 0
LEVEL_CLOSE = 1
LEVEL_DISAGREE = 2
# A field blank on either side. It is not a level with its own m/u: a blank
# says nothing about whether two records are the same, so it contributes no
# evidence either way and every computation skips it.
LEVEL_MISSING = -1
#: Number of real levels (exact, close, disagree) each comparison has.
LEVEL_COUNT = 3

# Character-level similarity (1 - edit distance / longer length) at or above
# which a DISAGREE is a spelling variant rather than a different value. 0.85
# allows one edit in a value of 7 to 13 characters and two from 14: every
# one-letter typo ("Tam Ferrisen"/"Tam Ferrison", "Nell Orts"/"Nell Orta")
# qualifies, while "Marin Corvano"/"Maki Corvano" (two edits in 13) does not.
# Values under 7 characters never qualify, so short codes stay exact.
NEAR_MISS_SIMILARITY = 0.85

# Shortest token that may stand for a longer one as its prefix ("Univ" for
# "University", "Alex" for "Alexander"). Shorter tokens must match exactly, so
# "of", "st" or an initial never abbreviates anything.
MIN_ABBREVIATION_PREFIX = 3

_PUNCTUATION_SPLIT = re.compile(r"[^\w]+")

Record = Mapping[str, Any]


@dataclass(frozen=True)
class Comparison:
    """One field's contribution to the comparison vector.

    ``close_threshold`` is the token-set similarity at or above which two
    non-identical values count as the CLOSE level rather than DISAGREE.
    ``None`` collapses the field to exact/disagree, which is the right shape
    for identifiers.

    ``required`` makes agreement on this field a precondition for a match: a
    pair that disagrees on it, or lacks it on either side, is never a match,
    however strongly the other fields agree. EM weights are fitted from the
    corpus, and on a roster where blocking pairs teammates, agreeing on team
    and sport can outweigh two different names. Different people who share a
    team are exactly the pairs that must not merge.

    ``split_on_punctuation`` tokenizes on punctuation as well as whitespace
    when scoring the CLOSE level, so "Alder-Quinn" and "Alder Quinn"
    share their tokens. Off by default: in a code or a part number the
    punctuation can be what tells two values apart.

    ``distinct_on_mismatch`` (only with ``required``) makes a disagreement on
    this field a non-match verdict instead of leaving the pair undecided: two
    people with different names are different people. A field blank on either
    side is still undecided, because missing is not evidence. So is a spelling
    variant or an abbreviated form (see :func:`near_miss_comparison`). Off by
    default, because a nickname or a renamed record then reads as two entities.
    """

    field: str
    close_threshold: float | None = 0.9
    required: bool = False
    split_on_punctuation: bool = False
    distinct_on_mismatch: bool = False

    def __post_init__(self) -> None:
        if not self.field:
            raise ValueError("a comparison needs a 'field'")
        for name in ("required", "split_on_punctuation", "distinct_on_mismatch"):
            if not isinstance(getattr(self, name), bool):
                raise ValueError(f"comparison '{name}' must be true or false")
        if self.distinct_on_mismatch and not self.required:
            raise ValueError("comparison 'distinct_on_mismatch' needs 'required': true")


def normalize(value: Any) -> str:
    """Casefold, strip, and collapse internal whitespace. ``None`` is blank."""
    if value is None:
        return ""
    return " ".join(str(value).strip().casefold().split())


def field_value(record: Record, field: str) -> str:
    """The normalized value of ``field`` in ``record``; blank when absent."""
    return normalize(record.get(field))


def _token_list(value: str, *, split_on_punctuation: bool) -> list[str]:
    parts = _PUNCTUATION_SPLIT.split(value) if split_on_punctuation else value.split()
    return [part for part in parts if part]


def _tokens(value: str, *, split_on_punctuation: bool) -> set[str]:
    return set(_token_list(value, split_on_punctuation=split_on_punctuation))


def token_similarity(left: str, right: str, *, split_on_punctuation: bool = False) -> float:
    """Token-set Jaccard, the right shape for names and short descriptors.

    Not a character-level edit distance on purpose: "Smith Jane" and
    "Jane Smith" are the same person written two ways, and token-set similarity
    scores that 1.0 where edit distance would not. Such a pair lands on CLOSE,
    not EXACT. EXACT is reserved for strings identical after normalization, and
    keeping the two levels apart lets EM fit what a mere reordering is worth
    rather than assuming it equals an identical match.
    """
    left_tokens = _tokens(left, split_on_punctuation=split_on_punctuation)
    right_tokens = _tokens(right, split_on_punctuation=split_on_punctuation)
    if not left_tokens or not right_tokens:
        return 0.0
    intersection = len(left_tokens & right_tokens)
    if not intersection:
        return 0.0
    return intersection / len(left_tokens | right_tokens)


def compare_pair(
    left: Record,
    right: Record,
    comparisons: Sequence[Comparison],
) -> tuple[int, ...]:
    """Discretize one pair into a comparison vector.

    A field blank on either side scores LEVEL_MISSING, which carries no
    evidence. Counting it as DISAGREE makes a sparsely filled field (email,
    date of birth) vote against nearly every pair, so no pair can reach the
    match band at all.
    """
    vector: list[int] = []
    for comparison in comparisons:
        left_value = field_value(left, comparison.field)
        right_value = field_value(right, comparison.field)
        if not left_value or not right_value:
            vector.append(LEVEL_MISSING)
        elif left_value == right_value:
            vector.append(LEVEL_EXACT)
        elif comparison.close_threshold is None:
            vector.append(LEVEL_DISAGREE)
        elif (
            token_similarity(
                left_value,
                right_value,
                split_on_punctuation=comparison.split_on_punctuation,
            )
            >= comparison.close_threshold
        ):
            vector.append(LEVEL_CLOSE)
        else:
            vector.append(LEVEL_DISAGREE)
    return tuple(vector)


def bounded_edit_distance(left: str, right: str, limit: int) -> int | None:
    """Optimal-string-alignment distance when it is at most ``limit``, else None.

    Insertions, deletions, substitutions and adjacent transpositions each cost
    one, so "Jhon" against "John" is a single typo. Only the diagonal band of
    width ``limit`` is filled and the scan stops as soon as a whole row exceeds
    the limit, so a long value costs O(length x limit), not O(length squared).
    """
    if limit < 0 or abs(len(left) - len(right)) > limit:
        return None
    over = limit + 1
    width = len(right)
    before_previous: list[int] | None = None
    previous = [column if column <= limit else over for column in range(width + 1)]
    for row in range(1, len(left) + 1):
        current = [over] * (width + 1)
        if row <= limit:
            current[0] = row
        for column in range(max(1, row - limit), min(width, row + limit) + 1):
            cost = 0 if left[row - 1] == right[column - 1] else 1
            best = min(previous[column] + 1, current[column - 1] + 1, previous[column - 1] + cost)
            if (
                before_previous is not None
                and column > 1
                and left[row - 1] == right[column - 2]
                and left[row - 2] == right[column - 1]
            ):
                best = min(best, before_previous[column - 2] + 1)
            current[column] = min(best, over)
        if min(current) > limit:
            return None
        before_previous, previous = previous, current
    distance = previous[width]
    return distance if distance <= limit else None


def is_spelling_variant(left: str, right: str) -> bool:
    """Whether two different values are within typo distance of each other."""
    longest = max(len(left), len(right))
    limit = int(longest * (1.0 - NEAR_MISS_SIMILARITY) + 1e-9)
    return limit > 0 and bounded_edit_distance(left, right, limit) is not None


def _covers(short: Sequence[str], long: Sequence[str]) -> bool:
    """Whether each token of ``short`` claims its own token of ``long``.

    A token claims a token it equals, or one it is a prefix of when it is at
    least :data:`MIN_ABBREVIATION_PREFIX` characters. Exact tokens pair off
    first, which never costs a match: anything an abbreviation could take in
    an exact token's place it could take anyway. The leftover abbreviations
    then claim tokens longest first. Two prefixes either nest ("uni" and
    "univ") or claim disjoint tokens, so the longer one, whose tokens the
    shorter can also claim, choosing first is never worse: in "uni univ"
    against "university unit", "univ" takes "university" and leaves "unit".
    """
    pool = Counter(long)
    abbreviations: list[str] = []
    for token in short:
        if pool[token]:
            pool[token] -= 1
        elif len(token) < MIN_ABBREVIATION_PREFIX:
            return False
        else:
            abbreviations.append(token)
    candidates = list(pool.elements())
    for token in sorted(abbreviations, key=len, reverse=True):
        slot = next(
            (index for index, candidate in enumerate(candidates) if candidate.startswith(token)),
            None,
        )
        if slot is None:
            return False
        candidates.pop(slot)
    return True


def is_abbreviation(left: str, right: str) -> bool:
    """Whether one value is a shortened form of the other.

    True when every token of the value with fewer tokens equals, or is a prefix
    of at least :data:`MIN_ABBREVIATION_PREFIX` characters of, a distinct token
    of the other: "Illinois State Univ." in "Illinois State University",
    "Wofford" in "Wofford College". One token the other lacks rules it out, so
    "University of Georgia" is not contained in "Georgia Southern University".
    With equal token counts either side may be the abbreviation.

    Tokens always split on punctuation here, whatever the comparison's
    ``split_on_punctuation``: the period in "Univ." is the abbreviation mark,
    not part of the word. That is safe even for codes, because a near miss
    never matches a pair; it only stops the pair being ruled out.
    """
    left_tokens = _token_list(left, split_on_punctuation=True)
    right_tokens = _token_list(right, split_on_punctuation=True)
    if not left_tokens or not right_tokens:
        return False
    if len(left_tokens) > len(right_tokens):
        left_tokens, right_tokens = right_tokens, left_tokens
    if _covers(left_tokens, right_tokens):
        return True
    return len(left_tokens) == len(right_tokens) and _covers(right_tokens, left_tokens)


def _is_near_miss(left: str, right: str) -> bool:
    return is_spelling_variant(left, right) or is_abbreviation(left, right)


def near_miss_comparison(
    left: Record,
    right: Record,
    vector: Sequence[int],
    comparisons: Sequence[Comparison],
) -> Comparison | None:
    """The first similarity-scored field that DISAGREEs only by a typo or an
    abbreviation (:func:`is_spelling_variant`, :func:`is_abbreviation`).

    Such a pair is evidence of nothing the model can weigh: the vector cannot
    tell it from two unrelated values, so the linker may not call the pair a
    non-match. Fields configured exact/disagree (``close_threshold=None``) are
    identifiers, where one character is the whole difference, and are never
    near misses.
    """
    return next(
        (
            comparison
            for level, comparison in zip(vector, comparisons, strict=True)
            if level == LEVEL_DISAGREE
            and comparison.close_threshold is not None
            and _is_near_miss(
                field_value(left, comparison.field), field_value(right, comparison.field)
            )
        ),
        None,
    )


def required_fields_agree(vector: Sequence[int], comparisons: Sequence[Comparison]) -> bool:
    """Whether every ``required`` field is EXACT or CLOSE (never MISSING)."""
    return all(
        level in (LEVEL_EXACT, LEVEL_CLOSE)
        for level, comparison in zip(vector, comparisons, strict=True)
        if comparison.required
    )


def distinct_by_mismatch(
    vector: Sequence[int], comparisons: Sequence[Comparison]
) -> Comparison | None:
    """The first ``distinct_on_mismatch`` field the vector says DISAGREEs."""
    return next(
        (
            comparison
            for level, comparison in zip(vector, comparisons, strict=True)
            if comparison.distinct_on_mismatch and level == LEVEL_DISAGREE
        ),
        None,
    )


__all__ = [
    "LEVEL_CLOSE",
    "LEVEL_COUNT",
    "LEVEL_DISAGREE",
    "LEVEL_EXACT",
    "LEVEL_MISSING",
    "MIN_ABBREVIATION_PREFIX",
    "NEAR_MISS_SIMILARITY",
    "Comparison",
    "Record",
    "bounded_edit_distance",
    "compare_pair",
    "distinct_by_mismatch",
    "field_value",
    "is_abbreviation",
    "is_spelling_variant",
    "near_miss_comparison",
    "normalize",
    "required_fields_agree",
    "token_similarity",
]
