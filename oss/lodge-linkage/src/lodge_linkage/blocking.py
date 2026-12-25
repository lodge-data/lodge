"""Blocking: choose which pairs are worth scoring.

Scoring every pair of n records costs n squared. Blocking keeps only pairs
that share at least one blocking key, which is where nearly all true matches
live. A blocking rule is any callable that maps a record to the keys it should
be grouped under, so a rule can be an exact field, a prefix, a phonetic code,
or a nearest-neighbour bucket from your own index. :func:`candidate_pairs`
unions the pairs every rule produces.

Blocking only decides what gets scored. It never feeds the u estimate: u comes
from random pairs over the whole population (see :mod:`lodge_linkage.model`),
because blocked pairs are enriched for matches by construction.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from typing import TypeVar

from .comparisons import Record, field_value

K = TypeVar("K", bound=Hashable)

#: Maps one record to the blocking keys it belongs under. No keys, no pairs.
BlockingRule = Callable[[Record], Iterable[Hashable]]


class BlockTooLargeError(ValueError):
    """A single blocking key grouped more records than ``max_block_size``.

    Raised instead of silently skipping the block: skipping it would drop
    every true match inside it without a trace.
    """


def block_on(*fields: str, prefix: int | None = None) -> BlockingRule:
    """A rule that groups records agreeing on every one of ``fields``.

    Values are normalized (casefolded, whitespace collapsed) first. With
    ``prefix``, only the first ``prefix`` characters of each value count. A
    record blank on any of the fields gets no key under this rule.
    """
    if not fields:
        raise ValueError("block_on needs at least one field")
    if prefix is not None and prefix < 1:
        raise ValueError(f"block_on prefix must be at least 1; got {prefix}")

    def rule(record: Record) -> Iterable[Hashable]:
        values = [field_value(record, field) for field in fields]
        if not all(values):
            return ()
        if prefix is not None:
            values = [value[:prefix] for value in values]
        return ((fields, tuple(values)),)

    return rule


def candidate_pairs(
    records: Mapping[K, Record],
    rules: Sequence[BlockingRule],
    *,
    group_of: Callable[[K], Hashable] | None = None,
    max_block_size: int | None = None,
) -> list[tuple[K, K]]:
    """Every pair that shares a key under at least one rule, each pair once.

    Pairs are ordered by the records' position in ``records`` (left before
    right), and the list is sorted the same way, so output is deterministic.

    ``group_of`` restricts output to pairs from different groups, which turns
    deduplication into linkage between sources: pass a function returning the
    source of a record key, and pairs within one source are dropped.

    ``max_block_size`` raises :class:`BlockTooLargeError` when one key groups
    more records than that, because a key everyone shares (a blank-ish default,
    a country code) makes blocking quadratic again.
    """
    if not rules:
        raise ValueError("candidate_pairs needs at least one blocking rule")
    position = {key: index for index, key in enumerate(records)}
    pairs: set[tuple[K, K]] = set()
    for rule in rules:
        blocks: dict[Hashable, list[K]] = defaultdict(list)
        for key, record in records.items():
            for block_key in rule(record):
                blocks[block_key].append(key)
        for block_key, members in blocks.items():
            if max_block_size is not None and len(members) > max_block_size:
                raise BlockTooLargeError(
                    f"blocking key {block_key!r} groups {len(members)} records, more than "
                    f"max_block_size={max_block_size}; use a more selective rule"
                )
            for index, left in enumerate(members):
                for right in members[index + 1 :]:
                    if group_of is not None and group_of(left) == group_of(right):
                        continue
                    pairs.add((left, right) if position[left] < position[right] else (right, left))
    return sorted(pairs, key=lambda pair: (position[pair[0]], position[pair[1]]))


__all__ = ["BlockTooLargeError", "BlockingRule", "block_on", "candidate_pairs"]
