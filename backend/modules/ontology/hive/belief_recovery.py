"""Recover bounded Hive resolver state from the governed observation ledger."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlmodel import Session, col, select

from backend.core.tables.duckdb import query_datatable
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.hive.resolver import DEFAULT_STALE_AFTER, Belief
from backend.modules.ontology.observations.positional import utc


def recover_prior_beliefs(
    session: Session,
    *,
    project_id: uuid.UUID,
    source_path: str,
) -> list[Belief]:
    """Read the latest object beliefs and still-live tracklets from one feed."""

    table = session.exec(
        select(DataTable)
        .where(col(DataTable.project_id) == project_id)
        .where(col(DataTable.source_path) == source_path)
        .where(col(DataTable.archived_at).is_(None))
    ).first()
    if table is None:
        return []

    # The result is bounded by canonical objects plus currently live source
    # tracklets, so bridge startup does not scale with the ledger's age.
    present = {
        str(column.get("name")) for column in (table.columns or []) if isinstance(column, dict)
    }
    optional = [name for name in ("place", "extent_px") if name in present]
    selected = ", ".join(
        [
            "entity_key",
            "object_class",
            "observer",
            "local_id",
            "x",
            "y",
            "observed_at",
            *optional,
        ]
    )
    active_since = utc(datetime.now(timezone.utc) - DEFAULT_STALE_AFTER)
    # ``selected`` is assembled only from the fixed identifier allowlist above.
    query = f"""
        WITH bounds AS (
            SELECT CAST(? AS TIMESTAMPTZ) AS active_since
        ), ranked AS (
            SELECT {selected},
                   ROW_NUMBER() OVER (
                       PARTITION BY entity_key ORDER BY observed_at DESC
                   ) AS entity_rank,
                   ROW_NUMBER() OVER (
                       PARTITION BY observer, local_id ORDER BY observed_at DESC
                   ) AS tracklet_rank
            FROM dt
        )
        SELECT *,
               CASE
                   WHEN tracklet_rank = 1
                    AND CAST(observed_at AS TIMESTAMPTZ) >= bounds.active_since
                   THEN TRUE ELSE FALSE
               END AS active_tracklet
        FROM ranked, bounds
        WHERE entity_rank = 1
           OR (
               tracklet_rank = 1
               AND CAST(observed_at AS TIMESTAMPTZ) >= bounds.active_since
           )
        """  # nosec B608
    result = query_datatable(
        session,
        table,
        query,
        params=[active_since],
    )
    columns = list(getattr(result, "columns", []) or [])
    records = [
        row if isinstance(row, dict) else dict(zip(columns, row))
        for row in (getattr(result, "rows", []) or [])
    ]

    beliefs: dict[str, Belief] = {}
    for record in records:
        if int(record.get("entity_rank") or 0) != 1:
            continue
        key = str(record.get("entity_key") or "")
        if not key:
            continue
        observed_at = record.get("observed_at")
        beliefs[key] = Belief(
            entity_key=key,
            object_class=str(record.get("object_class") or "unknown"),
            observer=str(record.get("observer") or ""),
            x=float(record.get("x") or 0.0),
            y=float(record.get("y") or 0.0),
            last_seen=(
                utc(datetime.fromisoformat(str(observed_at)))
                if observed_at
                else datetime.now(timezone.utc)
            ),
            extent=float(record.get("extent_px") or 120.0),
            place=_clean(record.get("place")),
        )

    for record in records:
        if not record.get("active_tracklet"):
            continue
        belief = beliefs.get(str(record.get("entity_key") or ""))
        observer = str(record.get("observer") or "").strip()
        local_id = str(record.get("local_id") or "").strip()
        if belief is not None and observer and local_id:
            belief.tracklets.add((observer, local_id))
    return list(beliefs.values())


def _clean(value: object) -> str | None:
    cleaned = str(value or "").strip()
    return cleaned or None


__all__ = ["recover_prior_beliefs"]
