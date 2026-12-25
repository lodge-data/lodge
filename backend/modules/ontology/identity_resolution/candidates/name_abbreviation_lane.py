"""Candidate pairs between a one-word name and the full names it may stand for.

A roster's "LM", "Adrian" or "Will" shares too few trigrams or embedding
features with "Lena Morrow", "Adrian Holloway" or "William Abbott" for the fuzzy
lanes to pair them, so the match is never reviewed and the label stays a
separate record. This lane pairs each one-word name with the multi-word names
whose initials it spells (every word, or first and last), whose first word it
is, or, from three letters, whose first word it begins.

The pairs are candidates like any other: the adjudicator or a person decides
whether "LM" is Lena Morrow, and that decision holds on later runs. The lane
only makes sure the question is asked.

Every key (first word, its prefixes, both initials) is computed once per
entity and matched by equality, so the work is linear in the type's size. Each
one-word name keeps at most ``name_abbreviation_top_k`` partners, exact first
words first.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from lodge_linkage.comparisons import MIN_ABBREVIATION_PREFIX
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.candidates.blocking import (
    BlockedCandidatePairsResult,
)
from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    CandidatePools,
    CrossProjectSides,
)
from backend.modules.ontology.identity_resolution.name_rules.name_rule_sql import (
    normalized_name_sql,
)
from backend.modules.ontology.identity_resolution.type_scope import TypeCandidateScope
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

NAME_ABBREVIATION_RULE = "name_abbreviation"
DEFAULT_NAME_ABBREVIATION_TOP_K = 5
MAX_NAME_ABBREVIATION_TOP_K = 50
# The shortest one-word name that may match a longer first word by prefix:
# "Will" for William, never "Jo" for every Jo-name. The binary FS lane defers
# the same abbreviations rather than rejecting them, so the two share it.
_MIN_PREFIX_LETTERS = MIN_ABBREVIATION_PREFIX


def name_abbreviation_enabled(settings: dict[str, Any] | None) -> bool:
    return NAME_ABBREVIATION_RULE in ((settings or {}).get("blocking_rules") or [])


def name_abbreviation_top_k(settings: dict[str, Any]) -> int:
    return int(settings.get("name_abbreviation_top_k") or DEFAULT_NAME_ABBREVIATION_TOP_K)


def validate_name_abbreviation_settings(config: dict[str, Any]) -> None:
    value = config.get("name_abbreviation_top_k")
    if value is None:
        return
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= MAX_NAME_ABBREVIATION_TOP_K
    ):
        raise InvalidResolutionContractError(
            f"name_abbreviation_top_k must be an integer in [1, {MAX_NAME_ABBREVIATION_TOP_K}]"
        )


def name_abbreviation_pairs_sql(pools: CandidatePools) -> str:
    """One statement; a bipartite pass pairs a label only with the other side's names."""

    name = normalized_name_sql("e.canonical_name")
    scoped = pools.union_rows_sql(
        lambda pool, side: (
            f"""
            SELECT e.id, {pools.side_column_sql(side)} {name} AS name
            FROM entities e
            WHERE {pool.entity_predicate("e")}"""
        )
    )
    side, other_side = (", side", " AND k.side <> l.side") if pools.bipartite else ("", "")
    return f"""
        WITH scoped AS MATERIALIZED ({scoped}
        ),
        labels AS MATERIALIZED (
            SELECT id, name AS label{side} FROM scoped WHERE name ~ '^[a-z]{{2,12}}$'
        ),
        full_names AS MATERIALIZED (
            SELECT id{side}, words[1] AS first_word,
                array_to_string(
                    ARRAY(SELECT left(word, 1) FROM unnest(words) WITH ORDINALITY
                          AS w(word, position) ORDER BY position),
                    ''
                ) AS initials,
                left(words[1], 1) || left(words[cardinality(words)], 1) AS first_last
            FROM (
                SELECT id{side}, regexp_split_to_array(name, ' ') AS words
                FROM scoped
                WHERE position(' ' IN name) > 0
            ) split
        ),
        keys AS (
            SELECT id{side}, first_word AS key, true AS whole_word FROM full_names
            UNION ALL
            SELECT id{side}, initials, false FROM full_names WHERE length(initials) <= 4
            UNION ALL
            SELECT id{side}, first_last, false FROM full_names
            UNION ALL
            SELECT id{side}, left(first_word, n), false
            FROM full_names
            CROSS JOIN LATERAL generate_series(:min_prefix, length(first_word) - 1) AS n
        ),
        matches AS (
            SELECT l.id AS label_id, k.id AS full_id, bool_or(k.whole_word) AS whole_word
            FROM labels l
            JOIN keys k ON k.key = l.label
            WHERE k.id <> l.id{other_side}
            GROUP BY l.id, k.id
        ),
        ranked AS (
            SELECT label_id, full_id,
                row_number() OVER (
                    PARTITION BY label_id ORDER BY whole_word DESC, full_id
                ) AS rank
            FROM matches
        )
        SELECT
            LEAST(label_id, full_id)::text || ':' || GREATEST(label_id, full_id)::text
                AS pair_key,
            LEAST(label_id, full_id) AS left_id,
            GREATEST(label_id, full_id) AS right_id
        FROM ranked
        WHERE rank <= :top_k
        ORDER BY pair_key
    """


def name_abbreviation_pairs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    scope: TypeCandidateScope,
    top_k: int,
    cross: CrossProjectSides | None = None,
) -> BlockedCandidatePairsResult:
    """Every one-word name's candidate partners in the type, in one statement.

    With ``cross`` a name's partners come from the other pool only.
    """

    started = time.monotonic()
    pools = CandidatePools.resolve(
        tenant_id=tenant_id, project_id=project_id, scope=scope, cross=cross
    )
    rows = session.execute(
        text(name_abbreviation_pairs_sql(pools)),
        {"top_k": top_k, "min_prefix": _MIN_PREFIX_LETTERS, **pools.params()},
    ).all()
    pair_keys = [str(row.pair_key) for row in rows]
    entity_ids = {_uuid(row.left_id) for row in rows} | {_uuid(row.right_id) for row in rows}
    return BlockedCandidatePairsResult(
        pair_keys=pair_keys,
        entity_ids=entity_ids,
        stats={
            "source": NAME_ABBREVIATION_RULE,
            "candidate_pairs": len(pair_keys),
            "candidate_pairs_returned": len(pair_keys),
            "candidate_pairs_truncated": False,
            "name_abbreviation_ms": int((time.monotonic() - started) * 1000),
        },
    )


def _uuid(value: object) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
