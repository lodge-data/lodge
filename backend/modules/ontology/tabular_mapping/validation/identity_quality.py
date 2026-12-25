"""Source-agnostic identity quality checks for tabular ontology mappings."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.core.security.sql_safety import (
    quote_ident,
    validate_identifier,
)
from backend.core.tables.duckdb import (
    BlobUnavailableError,
    DuckDBQueryError,
    NoLiveTransactionError,
    query_datatable,
)
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    CompiledSourceIdentityContract,
    is_row_or_fact_entity_type,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidationError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IdentityDuplicateProfile:
    row_count: int
    duplicate_identity_blocks: int
    duplicate_identity_rows: int
    largest_duplicate_block: int
    divergent_payload_blocks: int
    largest_payload_variants: int
    source_tier: str
    samples: list[dict[str, Any]]


def mapped_entity_source_columns(
    *,
    identity_columns: list[str],
    name_column: str | None,
    property_mappings: list[dict[str, str]],
    name_template_tokens: tuple[str, ...],
) -> list[str]:
    """Return source columns that shape the projected entity payload."""

    columns: list[str] = []
    for column in [
        *identity_columns,
        *([name_column] if name_column is not None else []),
        *(item["column"] for item in property_mappings),
        *name_template_tokens,
    ]:
        if column and column not in columns:
            columns.append(column)
    return columns


def profile_identity_duplicates(
    session: Session,
    *,
    datatable: DataTable,
    identity_columns: list[str],
    payload_columns: list[str],
    sample_limit: int = 5,
) -> IdentityDuplicateProfile | None:
    """Profile identity duplicate blocks with set-based SQL.

    Returns ``None`` when the source rows are not currently readable. Callers
    that need source-readability as a hard gate should combine this with the
    source-health audit instead of interpreting ``None`` as clean.
    """

    safe_identity_columns = _safe_columns(identity_columns, label="identity column")
    safe_payload_columns = _safe_columns(payload_columns, label="payload column")
    if not safe_identity_columns:
        return None
    sample_limit = max(int(sample_limit), 0)
    summary_sql = _profile_sql(
        relation_sql="dt",
        identity_columns=safe_identity_columns,
        payload_columns=safe_payload_columns,
    )
    sample_sql = _sample_sql(
        relation_sql="dt",
        identity_columns=safe_identity_columns,
        payload_columns=safe_payload_columns,
        sample_limit=sample_limit,
    )
    try:
        summary_rows, sample_rows, source_tier = _query_duckdb(
            session,
            datatable=datatable,
            summary_sql=summary_sql,
            sample_sql=sample_sql,
        )
    except (NoLiveTransactionError, BlobUnavailableError) as exc:
        logger.info(
            "identity-quality profile skipped transaction source for datatable=%s: %s",
            datatable.id,
            exc.__class__.__name__,
        )
        return None
    except DuckDBQueryError as exc:
        logger.info(
            "identity-quality profile skipped transaction source for datatable=%s: %s",
            datatable.id,
            exc.__class__.__name__,
        )
        return None
    if not summary_rows:
        return IdentityDuplicateProfile(
            row_count=0,
            duplicate_identity_blocks=0,
            duplicate_identity_rows=0,
            largest_duplicate_block=0,
            divergent_payload_blocks=0,
            largest_payload_variants=0,
            source_tier=source_tier,
            samples=[],
        )
    summary = summary_rows[0]
    return IdentityDuplicateProfile(
        row_count=_as_int(summary.get("row_count")),
        duplicate_identity_blocks=_as_int(summary.get("duplicate_identity_blocks")),
        duplicate_identity_rows=_as_int(summary.get("duplicate_identity_rows")),
        largest_duplicate_block=_as_int(summary.get("largest_duplicate_block")),
        divergent_payload_blocks=_as_int(summary.get("divergent_payload_blocks")),
        largest_payload_variants=_as_int(summary.get("largest_payload_variants")),
        source_tier=source_tier,
        samples=sample_rows,
    )


def varying_columns_by_identity(
    session: Session,
    *,
    datatable: DataTable,
    identity_columns: list[str],
    columns: list[str],
) -> dict[str, int] | None:
    """Per column, how many identities hold more than one distinct value of it.

    One set-based pass over the whole table. A blank is not a different value
    (``COUNT(DISTINCT)`` skips NULL), so a row that leaves the column empty
    does not count as a change. Returns ``None`` when the source rows are not
    currently readable.
    """

    safe_identity = _safe_columns(identity_columns, label="identity column")
    safe_columns = _safe_columns(columns, label="property column")
    if not safe_identity or not safe_columns:
        return {}
    identity_expr = ", ".join(_quoted(column) for column in safe_identity)
    per_block = ", ".join(
        f"COUNT(DISTINCT {_quoted(column)}) AS v_{index}"
        for index, column in enumerate(safe_columns)
    )
    totals = ", ".join(
        f"COALESCE(SUM(CASE WHEN v_{index} > 1 THEN 1 ELSE 0 END), 0) AS c_{index}"
        for index in range(len(safe_columns))
    )
    sql = f"""
WITH blocks AS (
  SELECT {identity_expr}, {per_block}
  FROM dt
  GROUP BY {identity_expr}
  HAVING COUNT(*) > 1
)
SELECT {totals} FROM blocks
""".strip()
    try:
        rows = query_datatable(session, datatable, sql).rows
    except (NoLiveTransactionError, BlobUnavailableError, DuckDBQueryError) as exc:
        logger.info(
            "varying-column profile skipped for datatable=%s: %s",
            datatable.id,
            exc.__class__.__name__,
        )
        return None
    if not rows:
        return {}
    return {
        column: _as_int(rows[0].get(f"c_{index}"))
        for index, column in enumerate(safe_columns)
        if _as_int(rows[0].get(f"c_{index}")) > 0
    }


def _safe_columns(columns: list[str], *, label: str) -> list[str]:
    return [validate_identifier(column, label) for column in columns]


def _profile_sql(
    *,
    relation_sql: str,
    identity_columns: list[str],
    payload_columns: list[str],
) -> str:
    grouped = _grouped_duplicate_blocks_sql(
        relation_sql=relation_sql,
        identity_columns=identity_columns,
        payload_columns=payload_columns,
    )
    return f"""
WITH duplicate_blocks AS (
{grouped}
)
SELECT
  (SELECT COUNT(*) FROM {relation_sql}) AS row_count,
  COUNT(*) AS duplicate_identity_blocks,
  COALESCE(SUM(block_size), 0) AS duplicate_identity_rows,
  COALESCE(MAX(block_size), 0) AS largest_duplicate_block,
  COALESCE(SUM(CASE WHEN payload_variants > 1 THEN 1 ELSE 0 END), 0)
    AS divergent_payload_blocks,
  COALESCE(MAX(payload_variants), 0) AS largest_payload_variants
FROM duplicate_blocks
""".strip()


def _sample_sql(
    *,
    relation_sql: str,
    identity_columns: list[str],
    payload_columns: list[str],
    sample_limit: int,
) -> str:
    if sample_limit <= 0:
        return "SELECT * FROM (SELECT 1 AS empty_sample) WHERE 1 = 0"
    grouped = _grouped_duplicate_blocks_sql(
        relation_sql=relation_sql,
        identity_columns=identity_columns,
        payload_columns=payload_columns,
    )
    select_columns = ", ".join(_quoted(column) for column in identity_columns)
    return f"""
WITH duplicate_blocks AS (
{grouped}
)
SELECT {select_columns}, block_size, payload_variants
FROM duplicate_blocks
ORDER BY payload_variants DESC, block_size DESC
LIMIT {sample_limit}
""".strip()


def _grouped_duplicate_blocks_sql(
    *,
    relation_sql: str,
    identity_columns: list[str],
    payload_columns: list[str],
) -> str:
    identity_expr = ", ".join(_quoted(column) for column in identity_columns)
    payload_expr = _distinct_tuple_expr(payload_columns or identity_columns)
    return f"""
SELECT
  {identity_expr},
  COUNT(*) AS block_size,
  COUNT(DISTINCT {payload_expr}) AS payload_variants
FROM {relation_sql}
GROUP BY {identity_expr}
HAVING COUNT(*) > 1
""".strip()


def _distinct_tuple_expr(columns: list[str]) -> str:
    quoted = ", ".join(_quoted(column) for column in columns)
    return f"({quoted})"


def _quoted(column: str) -> str:
    return quote_ident(column)


def _query_duckdb(
    session: Session,
    *,
    datatable: DataTable,
    summary_sql: str,
    sample_sql: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    summary = query_datatable(session, datatable, summary_sql)
    samples = query_datatable(session, datatable, sample_sql)
    return summary.rows, samples.rows, "transaction"


def _as_int(value: Any) -> int:
    if value is None:
        return 0
    return int(value)


def validate_row_fact_identity_quality(
    session: Session,
    *,
    datatable: DataTable,
    entity_type: str,
    aggregation: str,
    identity_columns: list[str],
    name_column: str | None,
    property_mappings: list[dict[str, str]],
    name_template_tokens: tuple[str, ...],
    source_identity_contract: CompiledSourceIdentityContract | None,
) -> None:
    if aggregation != "row_per_entity" or not is_row_or_fact_entity_type(entity_type):
        return
    payload_columns = mapped_entity_source_columns(
        identity_columns=identity_columns,
        name_column=name_column,
        property_mappings=property_mappings,
        name_template_tokens=name_template_tokens,
    )
    profile = profile_identity_duplicates(
        session,
        datatable=datatable,
        identity_columns=identity_columns,
        payload_columns=payload_columns,
    )
    if profile is None:
        return
    max_block = _max_duplicate_block_size(source_identity_contract)
    failures: list[str] = []
    if profile.largest_duplicate_block > max_block:
        failures.append(
            "largest duplicate identity block "
            f"{profile.largest_duplicate_block} exceeds max_duplicate_block_size={max_block}"
        )
    if profile.divergent_payload_blocks > 0:
        failures.append(
            f"{profile.divergent_payload_blocks} duplicate identity block(s) map to "
            "multiple distinct entity payloads"
        )
    if not failures:
        return
    samples = _identity_quality_sample_summary(profile.samples, identity_columns=identity_columns)
    sample_text = f" Sample blocks: {samples}." if samples else ""
    raise MappingValidationError(
        "row_per_entity mappings for row/fact entity types require identity_columns "
        "that uniquely determine the projected row payload. "
        f"{'; '.join(failures)} across {profile.row_count} source rows "
        f"from {profile.source_tier}.{sample_text} "
        "Add source-defined identity columns that distinguish the rows, or choose "
        "latest_per_identity/time_series when this source intentionally groups rows."
    )


def _max_duplicate_block_size(
    source_identity_contract: CompiledSourceIdentityContract | None,
) -> int:
    if source_identity_contract is None:
        return 1
    raw_value = source_identity_contract.activation_gate_config.get("max_duplicate_block_size")
    if not isinstance(raw_value, int | str):
        return 1
    try:
        value = int(raw_value)
    except ValueError:
        return 1
    return max(value, 1)


def _identity_quality_sample_summary(
    samples: list[dict[str, Any]],
    *,
    identity_columns: list[str],
) -> str:
    rendered: list[str] = []
    for sample in samples[:3]:
        identity = {column: sample.get(column) for column in identity_columns}
        rendered.append(
            f"identity={identity!r} block_size={sample.get('block_size')} "
            f"payload_variants={sample.get('payload_variants')}"
        )
    return "; ".join(rendered)
