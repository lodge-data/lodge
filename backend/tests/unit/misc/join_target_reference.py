"""The pre-DuckDB join-target resolver, kept verbatim as an equivalence oracle.

``reference_join_targets`` is the Python implementation
``join_targets.JoinTargetStore`` replaced. Every fixture in
``test_tabular_mapping_join_targets`` runs through both and must agree
exactly: per-row identities (values AND order), per-match valid windows,
and the distinct target row keys.
"""

from __future__ import annotations

import random
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from backend.modules.ontology.tabular_mapping.common import _json_hash
from backend.modules.ontology.tabular_mapping.materialization.join_targets import (
    _collapse_integral,
    _join_match_key,
)
from backend.modules.ontology.tabular_mapping.valid_time import (
    relationship_declares_interval,
    relationship_valid_interval,
)


def reference_join_targets(
    rel: dict[str, Any], join_rows: list[dict[str, Any]], rows: list[dict[str, Any]]
) -> tuple[dict[int, list[dict[str, Any]]], dict[tuple[int, str], tuple[Any, Any]]]:
    join_source_cols = list(rel["join_source_columns"])
    join_target_cols = list(rel["join_target_columns"])
    target_cols = list(rel["target_identity_columns"])
    has_interval = relationship_declares_interval(rel)
    targets_by_join_key: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    seen_identities_by_join_key: dict[tuple[str, ...], set[str]] = {}
    intervals: dict[tuple[tuple[str, ...], str], tuple[Any, Any]] = {}
    for join_row in join_rows:
        source_values = [join_row.get(column) for column in join_source_cols]
        target_identity = {
            target_col: _collapse_integral(join_row.get(join_col))
            for join_col, target_col in zip(join_target_cols, target_cols)
        }
        if any(value in (None, "") for value in source_values) or any(
            value in (None, "") for value in target_identity.values()
        ):
            continue
        join_key = tuple(_join_match_key(value) for value in source_values)
        identity_hash = _json_hash(target_identity)
        if has_interval:
            row_from, row_to = relationship_valid_interval(rel, join_row, idx_label="join row")
            prior = intervals.get((join_key, identity_hash))
            if prior is None:
                intervals[(join_key, identity_hash)] = (row_from, row_to)
            else:
                union_from = (
                    None if prior[0] is None or row_from is None else min(prior[0], row_from)
                )
                union_to = None if prior[1] is None or row_to is None else max(prior[1], row_to)
                intervals[(join_key, identity_hash)] = (union_from, union_to)
        seen = seen_identities_by_join_key.setdefault(join_key, set())
        if identity_hash in seen:
            continue
        seen.add(identity_hash)
        targets_by_join_key.setdefault(join_key, []).append(target_identity)
    identities_by_row: dict[int, list[dict[str, Any]]] = {}
    intervals_by_row: dict[tuple[int, str], tuple[Any, Any]] = {}
    source_cols = list(rel["source_columns"])
    for row_index, row in enumerate(rows):
        source_values = [row.get(column) for column in source_cols]
        if any(value in (None, "") for value in source_values):
            continue
        join_key = tuple(_join_match_key(value) for value in source_values)
        matched = targets_by_join_key.get(join_key)
        if matched:
            identities_by_row[row_index] = matched
            if has_interval:
                for target_identity in matched:
                    interval = intervals.get((join_key, _json_hash(target_identity)))
                    if interval is not None:
                        intervals_by_row[(row_index, _json_hash(target_identity))] = interval
    return identities_by_row, intervals_by_row


_KEY_POOL: list[Any] = [
    275,
    275.0,
    "275",
    Decimal("275.0"),
    "0275",
    "abc",
    "ABC",
    None,
    "",
    0,
    0.0,
    "0",
    False,
    12.5,
    "12.5",
    "x y",
    'q"uote',
    "ü",
    2**40,
]
_INTERVAL_POOL: list[Any] = [
    None,
    "",
    2019,
    2021.0,
    "2022",
    "2020-03-04",
    "2023-01-02T03:04:05Z",
    datetime(2018, 6, 1, 12, tzinfo=timezone.utc),
    datetime(2017, 6, 1, 12),
    date(2016, 2, 29),
]


def _random_fixture(seed: int, *, key_width: int, with_interval: bool) -> dict[str, Any]:
    rng = random.Random(seed)
    src_cols = [f"src_{index}" for index in range(key_width)]
    join_src_cols = [f"jsrc_{index}" for index in range(key_width)]
    join_target_cols = ["jt_id", "jt_code"]
    target_cols = ["id", "code"]
    rows = [
        {column: rng.choice(_KEY_POOL) for column in src_cols} | {"other": rng.random()}
        for _ in range(rng.randint(0, 60))
    ]
    join_rows = []
    for _ in range(rng.randint(0, 120)):
        join_row = {column: rng.choice(_KEY_POOL) for column in join_src_cols}
        join_row |= {column: rng.choice(_KEY_POOL) for column in join_target_cols}
        if with_interval:
            join_row["from"] = rng.choice(_INTERVAL_POOL)
            join_row["to"] = rng.choice(_INTERVAL_POOL)
        join_rows.append(join_row)
    rel = {
        "relationship_type": "links_to",
        "source_columns": src_cols,
        "target_identity_columns": target_cols,
        "join_table_id": str(uuid.uuid4()),
        "join_source_columns": join_src_cols,
        "join_target_columns": join_target_cols,
    }
    if with_interval:
        rel["valid_from_column"] = "from"
        rel["valid_to_column"] = "to"
    return {"rel": rel, "rows": rows, "join_rows": join_rows}


KEY_POOL: list[Any] = [
    275,
    275.0,
    "275",
    Decimal("275.0"),
    "0275",
    "abc",
    "ABC",
    None,
    "",
    0,
    0.0,
    "0",
    False,
    12.5,
    "12.5",
    "x y",
    'q"uote',
    "ü",
    2**40,
]
INTERVAL_POOL: list[Any] = [
    None,
    "",
    2019,
    2021.0,
    "2022",
    "2020-03-04",
    "2023-01-02T03:04:05Z",
    datetime(2018, 6, 1, 12, tzinfo=timezone.utc),
    datetime(2017, 6, 1, 12),
    date(2016, 2, 29),
]


def random_fixture(seed: int, *, key_width: int, with_interval: bool) -> dict[str, Any]:
    """Source rows, join rows, and a join-form relationship with mixed key typing."""
    rng = random.Random(seed)
    src_cols = [f"src_{index}" for index in range(key_width)]
    join_src_cols = [f"jsrc_{index}" for index in range(key_width)]
    join_target_cols = ["jt_id", "jt_code"]
    target_cols = ["id", "code"]
    rows = [
        {column: rng.choice(KEY_POOL) for column in src_cols} | {"other": rng.random()}
        for _ in range(rng.randint(0, 60))
    ]
    join_rows = []
    for _ in range(rng.randint(0, 120)):
        join_row = {column: rng.choice(KEY_POOL) for column in join_src_cols}
        join_row |= {column: rng.choice(KEY_POOL) for column in join_target_cols}
        if with_interval:
            join_row["from"] = rng.choice(INTERVAL_POOL)
            join_row["to"] = rng.choice(INTERVAL_POOL)
        join_rows.append(join_row)
    rel = {
        "relationship_type": "links_to",
        "source_columns": src_cols,
        "target_identity_columns": target_cols,
        "join_table_id": str(uuid.uuid4()),
        "join_source_columns": join_src_cols,
        "join_target_columns": join_target_cols,
    }
    if with_interval:
        rel["valid_from_column"] = "from"
        rel["valid_to_column"] = "to"
    return {"rel": rel, "rows": rows, "join_rows": join_rows}


__all__ = ["INTERVAL_POOL", "KEY_POOL", "random_fixture", "reference_join_targets"]
