"""One run of the public two-list matcher, end to end, in memory.

Validate the two lists, normalize every row, price the embedding work and
refuse a run over the cost cap before anything is spent, block with the
hosted embedder, score the blocked pairs with Fellegi-Sunter, and summarize.
Nothing is written anywhere: the lists live in this call's memory only.

The undecided pairs are never sent to a model here. They are counted, a few
are returned as examples, and the visitor is told that Lodge resolves them.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass

from backend.modules.list_match.blocking import (
    EmbedTexts,
    candidate_pairs,
    embed_unique,
    unique_blocking_texts,
)
from backend.modules.list_match.normalize import FIELDS, MatchRecord, normalize_record
from backend.modules.list_match.scoring import MATCH, NON_MATCH, UNDECIDED, ScoredPair, score_pairs

#: Rows accepted per list.
MAX_ROWS = 5_000
#: Characters accepted per mapped field. A longer value is refused, never cut.
MAX_FIELD_CHARS = 300
#: Undecided pairs returned as examples.
EXAMPLE_LIMIT = 10

CountTokens = Callable[[list[str]], int]


class ListMatchInputError(ValueError):
    """The submitted lists cannot be matched as sent; the message says why."""


class ListMatchCostCapExceeded(ValueError):
    """The run would cost more than the per-run cap; nothing was spent."""


@dataclass(frozen=True)
class EmbeddingPrice:
    model: str
    usd_per_million_tokens: float


def _validate(label: str, rows: Sequence[dict[str, str]]) -> None:
    if not rows:
        raise ListMatchInputError(f"List {label} has no rows.")
    if len(rows) > MAX_ROWS:
        raise ListMatchInputError(
            f"List {label} has {len(rows):,} rows. "
            f"The free tool matches up to {MAX_ROWS:,} per list."
        )
    for index, row in enumerate(rows, start=1):
        for field in FIELDS:
            value = row.get(field, "")
            if len(value) > MAX_FIELD_CHARS:
                raise ListMatchInputError(
                    f"Row {index} of list {label} has a {field.replace('_', ' ')} of "
                    f"{len(value):,} characters. The limit is {MAX_FIELD_CHARS}."
                )


def _records(rows: Sequence[dict[str, str]]) -> tuple[list[MatchRecord], list[int]]:
    """Normalized rows that have a name, and their indexes in the submitted list."""
    records: list[MatchRecord] = []
    positions: list[int] = []
    for index, row in enumerate(rows):
        record = normalize_record(row)
        if record.name:
            records.append(record)
            positions.append(index)
    return records, positions


def _pair_json(pair: ScoredPair, left_rows: list[int], right_rows: list[int]) -> dict:
    return {
        "a_row": left_rows[pair.left],
        "b_row": right_rows[pair.right],
        "probability": pair.probability,
        "evidence": [asdict(item) for item in pair.evidence],
        **({"reason": pair.reason} if pair.reason else {}),
    }


def _examples(undecided: list[ScoredPair]) -> list[ScoredPair]:
    """Up to ``EXAMPLE_LIMIT`` undecided pairs spread across the probability range."""
    ordered = sorted(undecided, key=lambda pair: (-pair.probability, pair.left, pair.right))
    if len(ordered) <= EXAMPLE_LIMIT:
        return ordered
    step = len(ordered) / EXAMPLE_LIMIT
    return [ordered[int(index * step)] for index in range(EXAMPLE_LIMIT)]


def run_list_match(
    list_a: Sequence[dict[str, str]],
    list_b: Sequence[dict[str, str]],
    *,
    embed_texts: EmbedTexts,
    count_tokens: CountTokens,
    tokens_exact: bool,
    price: EmbeddingPrice,
    cost_cap_usd: float,
) -> dict:
    """Match ``list_a`` against ``list_b`` and return the visitor's summary.

    ``tokens_exact`` says whether ``count_tokens`` is the embedder's billed
    count or an upper bound on it. Either way the cap is checked against it,
    and the summary says which, so a bound is never shown as the bill.
    """
    started = time.monotonic()
    _validate("A", list_a)
    _validate("B", list_b)
    left, left_rows = _records(list_a)
    right, right_rows = _records(list_b)
    if not left or not right:
        raise ListMatchInputError("Each list needs at least one row with a name.")

    texts = unique_blocking_texts(left, right)
    tokens = count_tokens(texts)
    cost_usd = tokens * price.usd_per_million_tokens / 1_000_000
    if cost_usd > cost_cap_usd:
        raise ListMatchCostCapExceeded(
            f"These lists would cost ${cost_usd:.4f} to match, over the free tool's "
            f"${cost_cap_usd:.4f} limit per run. Shorten the longest fields or split the files."
        )

    vectors = embed_unique(texts, embed_texts)
    pairs = candidate_pairs(left, right, vectors)
    scored = score_pairs(left, right, pairs)

    by_verdict: dict[str, list[ScoredPair]] = {MATCH: [], UNDECIDED: [], NON_MATCH: []}
    touched_left: set[int] = set()
    touched_right: set[int] = set()
    for pair in scored:
        by_verdict[pair.verdict].append(pair)
        if pair.verdict != NON_MATCH:
            touched_left.add(pair.left)
            touched_right.add(pair.right)
    matches, undecided = by_verdict[MATCH], by_verdict[UNDECIDED]
    non_matches = len(by_verdict[NON_MATCH])
    matches.sort(key=lambda pair: (-pair.probability, pair.left, pair.right))

    return {
        "lists": {
            "a": {"rows": len(list_a), "rows_without_name": len(list_a) - len(left)},
            "b": {"rows": len(list_b), "rows_without_name": len(list_b) - len(right)},
        },
        "pairs_scored": len(scored),
        "matches": [_pair_json(pair, left_rows, right_rows) for pair in matches],
        "non_matches": non_matches,
        "unmatched": {"a": len(left) - len(touched_left), "b": len(right) - len(touched_right)},
        "needs_judgment": {
            "count": len(undecided),
            "examples": [_pair_json(pair, left_rows, right_rows) for pair in _examples(undecided)],
        },
        "cost": {
            "embedding_model": price.model,
            "embedding_tokens": tokens,
            "embedding_tokens_exact": tokens_exact,
            "embedding_cost_usd": round(cost_usd, 6),
            "cost_cap_usd": cost_cap_usd,
        },
        "elapsed_ms": int((time.monotonic() - started) * 1000),
    }


__all__ = [
    "EXAMPLE_LIMIT",
    "MAX_FIELD_CHARS",
    "MAX_ROWS",
    "EmbeddingPrice",
    "ListMatchCostCapExceeded",
    "ListMatchInputError",
    "run_list_match",
]
