"""Provenance row extraction for tabular source recovery."""

from __future__ import annotations

import json
import uuid

import pandas as pd
from sqlalchemy import text
from sqlmodel import Session


def full_provenance_row_stats(
    session: Session,
    *,
    mapping_id: uuid.UUID,
    datatable_id: uuid.UUID,
    materialization_run_id: uuid.UUID,
    visible_columns: list[str],
) -> dict[str, int]:
    result = session.execute(
        text(
            """
            WITH complete_rows AS (
                SELECT c.source_columns
                FROM entity_tabular_contributions c
                CROSS JOIN LATERAL (
                    SELECT jsonb_agg(k ORDER BY k) AS keys
                    FROM jsonb_object_keys(c.source_columns) AS k
                ) s
                WHERE c.mapping_id = :mapping_id
                  AND c.datatable_id = :datatable_id
                  AND c.materialization_run_id = :materialization_run_id
                  AND s.keys = CAST(:visible_columns AS jsonb)
            )
            SELECT count(DISTINCT source_columns)::bigint AS row_count
            FROM complete_rows
            """
        ),
        {
            "mapping_id": mapping_id,
            "datatable_id": datatable_id,
            "materialization_run_id": materialization_run_id,
            "visible_columns": json.dumps(sorted(visible_columns)),
        },
    ).mappings().one()
    return {"row_count": int(result["row_count"] or 0)}


def dataframe_from_provenance(
    session: Session,
    *,
    mapping_id: uuid.UUID,
    datatable_id: uuid.UUID,
    materialization_run_id: uuid.UUID,
    visible_columns: list[str],
) -> pd.DataFrame:
    rows = session.execute(
        text(
            """
            WITH complete_rows AS (
                SELECT
                    c.source_columns,
                    c.created_at,
                    c.id
                FROM entity_tabular_contributions c
                CROSS JOIN LATERAL (
                    SELECT jsonb_agg(k ORDER BY k) AS keys
                    FROM jsonb_object_keys(c.source_columns) AS k
                ) s
                WHERE c.mapping_id = :mapping_id
                  AND c.datatable_id = :datatable_id
                  AND c.materialization_run_id = :materialization_run_id
                  AND s.keys = CAST(:visible_columns AS jsonb)
            ),
            distinct_rows AS (
                SELECT
                    source_columns,
                    min(created_at) AS first_created_at,
                    min(id::text) AS first_id
                FROM complete_rows
                GROUP BY source_columns
            )
            SELECT source_columns
            FROM distinct_rows
            ORDER BY first_created_at ASC, first_id ASC
            """
        ),
        {
            "mapping_id": mapping_id,
            "datatable_id": datatable_id,
            "materialization_run_id": materialization_run_id,
            "visible_columns": json.dumps(sorted(visible_columns)),
        },
    ).all()
    records = [{name: (row[0] or {}).get(name) for name in visible_columns} for row in rows]
    return pd.DataFrame(records)
