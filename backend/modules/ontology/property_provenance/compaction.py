"""Compaction helpers for redundant high-cardinality property provenance locators."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session


@dataclass(frozen=True)
class TabularPropertySourceLocatorCompactionResult:
    candidate_rows: int
    rows_compacted: int
    batches: int
    dry_run: bool


def compact_tabular_property_source_locators(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    dry_run: bool = False,
    batch_size: int = 50_000,
    max_batches: int | None = None,
) -> TabularPropertySourceLocatorCompactionResult:
    """Reduce tabular property provenance source locators to their row key.

    For rows emitted by tabular ontology materialization, source columns,
    identity values, and optional source transaction id are typed columns on the
    same row. The JSON locator only needs to identify the source row.
    """

    normalized_batch_size = max(1, int(batch_size))
    params = {
        "tenant_id": tenant_id,
        "tenant_filter_enabled": tenant_id is not None,
        "project_id": project_id,
        "project_filter_enabled": project_id is not None,
        "batch_size": normalized_batch_size,
    }
    candidate_rows = int(
        session.execute(text(_TABULAR_PROPERTY_SOURCE_LOCATOR_COUNT_SQL), params).scalar() or 0
    )
    if dry_run or candidate_rows == 0:
        return TabularPropertySourceLocatorCompactionResult(
            candidate_rows=candidate_rows,
            rows_compacted=0,
            batches=0,
            dry_run=dry_run,
        )

    rows_compacted = 0
    batches = 0
    while max_batches is None or batches < max_batches:
        batch_rows = int(
            session.execute(text(_TABULAR_PROPERTY_SOURCE_LOCATOR_UPDATE_SQL), params).scalar()
            or 0
        )
        if batch_rows == 0:
            break
        rows_compacted += batch_rows
        batches += 1
        if batch_rows < normalized_batch_size:
            break

    return TabularPropertySourceLocatorCompactionResult(
        candidate_rows=candidate_rows,
        rows_compacted=rows_compacted,
        batches=batches,
        dry_run=False,
    )


_TABULAR_PROPERTY_SOURCE_LOCATOR_FILTER_SQL = """
    provenance.source_kind = 'datatable'
    AND provenance.source_locator ? 'row_key'
    AND (
        provenance.source_locator ? 'identity'
        OR provenance.source_locator ? 'cell'
        OR provenance.source_locator ? 'columns'
        OR provenance.source_locator ? 'transaction_id'
    )
    AND jsonb_array_length(provenance.source_columns) > 0
    AND jsonb_typeof(provenance.identity_values) = 'object'
    AND (
        :tenant_filter_enabled IS FALSE
        OR (
            (:tenant_id IS NULL AND provenance.tenant_id IS NULL)
            OR provenance.tenant_id = :tenant_id
        )
    )
    AND (:project_filter_enabled IS FALSE OR provenance.project_id = :project_id)
    """

_TABULAR_PROPERTY_SOURCE_LOCATOR_COUNT_SQL = "\n".join(
    (
        """
    SELECT count(*)::bigint
    FROM ontology_property_provenance provenance
    WHERE
    """,
        _TABULAR_PROPERTY_SOURCE_LOCATOR_FILTER_SQL,
    )
)

_TABULAR_PROPERTY_SOURCE_LOCATOR_UPDATE_SQL = "\n".join(
    (
        """
    WITH compactable AS (
        SELECT provenance.ctid
        FROM ontology_property_provenance provenance
        WHERE
    """,
        _TABULAR_PROPERTY_SOURCE_LOCATOR_FILTER_SQL,
        """
        ORDER BY provenance.id
        LIMIT :batch_size
    ),
    updated AS (
        UPDATE ontology_property_provenance provenance
        SET source_locator = jsonb_build_object('row_key', provenance.source_locator -> 'row_key')
        FROM compactable
        WHERE provenance.ctid = compactable.ctid
        RETURNING 1
    )
    SELECT count(*)::bigint
    FROM updated
    """,
    )
)


__all__ = [
    "TabularPropertySourceLocatorCompactionResult",
    "compact_tabular_property_source_locators",
]
