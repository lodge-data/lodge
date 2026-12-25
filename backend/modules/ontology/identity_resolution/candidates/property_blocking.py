"""Contract-driven property block SQL for identity resolution candidates."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
        CandidatePools,
    )


def property_block_rules_json(rules: list[dict[str, object]] | None) -> str:
    """Serialize valid contract property rules for set-based SQL blocking."""

    normalized: list[dict[str, object]] = []
    for rule in rules or []:
        if str(rule.get("kind") or "").strip() != "conflicting_property":
            continue
        if rule.get("blocking") is not True:
            continue
        raw_path = rule.get("path")
        if isinstance(raw_path, str):
            path = [part for part in raw_path.split(".") if part]
        elif isinstance(raw_path, list):
            path = [str(part).strip() for part in raw_path if str(part).strip()]
        else:
            path = []
        if not path:
            continue
        normalized.append(
            {
                "ordinal": len(normalized),
                "path": path,
                "normalization": str(rule.get("normalization") or "text").strip(),
            }
        )
    return json.dumps(normalized, separators=(",", ":"))


def property_blocks_sql(pools: CandidatePools) -> str:
    """Build equality blocks from contract-declared identity properties."""

    side = ",\n                entity.side" if pools.bipartite else ""

    normalized_text = """
        NULLIF(
            btrim(
                regexp_replace(
                    lower(coalesce(entity.properties #>> rule.path, '')),
                    '[^a-z0-9]+',
                    ' ',
                    'g'
                )
            ),
            ''
        )
    """
    normalized_address = f"""
        btrim(
            regexp_replace(
                regexp_replace(
                    {normalized_text},
                    '\\m(north|south|east|west|n|s|e|w)\\M',
                    ' ',
                    'g'
                ),
                '\\m(avenue|ave|boulevard|blvd|drive|dr|highway|hwy|lane|ln|road|rd|route|rt|street|st)\\M',
                ' ',
                'g'
            )
        )
    """
    state_suffix = (
        " (al|ak|az|ar|ca|co|ct|de|fl|ga|hi|id|il|in|ia|ks|ky|la|me|md|ma|mi|mn|"
        "ms|mo|mt|ne|nv|nh|nj|nm|ny|nc|nd|oh|ok|or|pa|ri|sc|sd|tn|tx|ut|vt|va|wa|"
        "wv|wi|wy)$"
    )
    normalized_location = f"""
        regexp_replace(
            regexp_replace({normalized_text}, '^city of ', ''),
            '{state_suffix}',
            ''
        )
    """
    return f"""
        WITH rules AS (
            SELECT ordinal, path, normalization
            FROM jsonb_to_recordset(CAST(:property_block_rules AS jsonb))
                AS configured(ordinal integer, path text[], normalization text)
        ),
        values AS (
            SELECT
                entity.id{side},
                rule.ordinal,
                CASE rule.normalization
                    WHEN 'address' THEN {normalized_address}
                    WHEN 'location_name' THEN {normalized_location}
                    ELSE {normalized_text}
                END AS normalized_value
            FROM active_entities entity
            CROSS JOIN rules rule
        )
        SELECT
            'property:' || ordinal::text || ':' || normalized_value AS block_key,
            {pools.block_members_sql("id")},
            'conflicting_property'::text AS block_type
        FROM values
        WHERE normalized_value IS NOT NULL
        GROUP BY ordinal, normalized_value
        HAVING {pools.block_having_sql("id")}
            {_shard_having_sql("ordinal::text || ':' || normalized_value")}
    """


def _shard_having_sql(key_expr: str) -> str:
    return (
        "AND (:shard_count <= 1 OR "
        f"mod(abs(hashtextextended({key_expr}, 0)), :shard_count) = :shard_index)"
    )
