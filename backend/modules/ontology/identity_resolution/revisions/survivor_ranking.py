"""The one ranking that elects a survivor for a new cluster (guarantee G6).

A cluster that already has a recorded survivor keeps it (see
``survivor_elections``). Ranking decides only a genuinely new cluster, and two
code paths do the deciding: the component path (``revision_components``, in
Python) and the disjoint-pair fast path (``revision_fast_pairs_sql``, in SQL).
They used to carry separate orderings, and the SQL one left out type depth and
the relationship penalty.

Both now read ``SURVIVOR_RANK_CRITERIA``. The Python key and the SQL row
comparison are generated from that one tuple, so a criterion added, removed or
reordered here changes both paths together.
``test_component_and_fast_pair_paths_elect_the_same_survivor`` elects the same
inputs through both and fails if they ever disagree.

The criteria, most significant first:

* ``relationship_penalty``: how many typed relationship roles held by the
  cluster the candidate's type cannot fill. Fewer wins.
* ``type_depth``: depth in the rigid type DAG. The more specific type wins.
* ``mention_count``, ``source_document_count``: more support wins. These are
  mutable, which is why they only ever decide a new cluster.
* ``created_at``: the older entity wins.
* ``entity_id``: the final tie-break, so the order is total.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from backend.modules.ontology.identity_resolution.type_scope import normalize_type


@dataclass(frozen=True)
class RankCriterion:
    name: str
    #: Larger values win. Only numeric criteria may be descending.
    descending: bool = False


SURVIVOR_RANK_CRITERIA: tuple[RankCriterion, ...] = (
    RankCriterion("relationship_penalty"),
    RankCriterion("type_depth", descending=True),
    RankCriterion("mention_count", descending=True),
    RankCriterion("source_document_count", descending=True),
    RankCriterion("created_at"),
    RankCriterion("entity_id"),
)


def survivor_rank_key(
    *,
    relationship_penalty: int,
    type_depth: int,
    mention_count: int,
    source_document_count: int,
    created_at: datetime,
    entity_id: uuid.UUID,
) -> tuple[Any, ...]:
    """The sort key whose minimum is the survivor."""

    values: dict[str, Any] = {
        "relationship_penalty": relationship_penalty,
        "type_depth": type_depth,
        "mention_count": mention_count,
        "source_document_count": source_document_count,
        "created_at": created_at,
        # Text order of a uuid is its byte order, which is what Postgres sorts.
        "entity_id": str(entity_id),
    }
    return tuple(
        -values[criterion.name] if criterion.descending else values[criterion.name]
        for criterion in SURVIVOR_RANK_CRITERIA
    )


def survivor_rank_row_sql(columns: Mapping[str, str]) -> str:
    """A SQL row value that sorts like :func:`survivor_rank_key`.

    ``columns`` maps every criterion name to the SQL expression for it.
    """

    missing = [c.name for c in SURVIVOR_RANK_CRITERIA if c.name not in columns]
    if missing:
        raise ValueError(f"survivor rank row is missing columns: {missing}")
    parts = [
        f"-({columns[criterion.name]})" if criterion.descending else columns[criterion.name]
        for criterion in SURVIVOR_RANK_CRITERIA
    ]
    return "(" + ", ".join(parts) + ")"


def survivor_precedes_sql(left: Mapping[str, str], right: Mapping[str, str]) -> str:
    """SQL boolean: the left candidate is elected over the right one."""

    return f"{survivor_rank_row_sql(left)} <= {survivor_rank_row_sql(right)}"


def compatible_required_types(
    entity_types: Iterable[str],
    *,
    parent_by_type: Mapping[str, str | None],
) -> dict[str, list[str]]:
    """For each entity type, the normalized required types it can fill.

    The SQL path cannot walk the type DAG, so it receives this table instead.
    It mirrors ``same_or_descendant_type`` from one walk up the DAG: a type
    fills itself, and fills an ancestor only when both are defined types.
    ``test_compatible_types_answer_exactly_as_the_python_check_does`` pins the
    two together.
    """

    table: dict[str, list[str]] = {}
    for entity_type in entity_types:
        source = normalize_type(entity_type)
        compatible = [source]
        if source in parent_by_type:
            seen = {source}
            current = source
            while True:
                parent = parent_by_type.get(current)
                if not parent or parent in seen:
                    break
                seen.add(parent)
                if parent in parent_by_type:
                    compatible.append(parent)
                current = parent
        table[entity_type] = compatible
    return table


def sql_json_param(value: Mapping[str, Any]) -> str:
    """A JSON object bound as text and cast to jsonb in the statement."""

    return json.dumps(value, sort_keys=True)


__all__ = [
    "SURVIVOR_RANK_CRITERIA",
    "RankCriterion",
    "compatible_required_types",
    "sql_json_param",
    "survivor_precedes_sql",
    "survivor_rank_key",
    "survivor_rank_row_sql",
]
