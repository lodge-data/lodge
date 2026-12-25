"""Profile and aggregation-option routes for tabular ontology."""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.auth.tenant_capabilities import require_project_confined_tenant_capability
from backend.api.deps import get_session
from backend.api.tabular_ontology.common import _table_or_404
from backend.api.tabular_ontology.models import AggregationOption, AggregationOptions
from backend.core.auth.base import AuthUser
from backend.core.connectors.sources.registry import SourceRegistry
from backend.core.security.sql_safety import quote_ident, validate_identifier
from backend.core.tables.duckdb import DuckDBQueryError, NoLiveTransactionError
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfileRead
from backend.modules.ontology.tabular_mapping import latest_tabular_profile

logger = logging.getLogger(__name__)
router = APIRouter()


def _query_datatable(*args, **kwargs):
    import backend.api.tabular_ontology as facade

    return facade.query_datatable(*args, **kwargs)


def _profile_datatable_for_ontology(*args, **kwargs):
    import backend.api.tabular_ontology as facade

    return facade.profile_datatable_for_ontology(*args, **kwargs)


@router.get(
    "/tables/{table_id}/ontology/profile",
    response_model=Optional[TabularOntologyProfileRead],
)
def get_table_ontology_profile(
    table_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> Optional[TabularOntologyProfileRead]:
    with get_session() as session:
        table, project = _table_or_404(session, table_id=table_id, user=user)
        profile = latest_tabular_profile(session, datatable=table, tenant_id=project.tenant_id)
        if profile is None:
            return None
        return TabularOntologyProfileRead.model_validate(profile)


@router.post(
    "/tables/{table_id}/ontology/profile",
    response_model=TabularOntologyProfileRead,
    status_code=status.HTTP_201_CREATED,
)
def create_table_ontology_profile(
    table_id: uuid.UUID,
    sample_limit: int = Query(default=20, ge=1, le=100),
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyProfileRead:
    with get_session() as session:
        table, project = _table_or_404(session, table_id=table_id, user=user)
        from backend.modules.quality.column_stats import TableSampleBudgetExceeded

        try:
            profile = _profile_datatable_for_ontology(
                session,
                datatable=table,
                tenant_id=project.tenant_id,
                sample_limit=sample_limit,
            )
        except TableSampleBudgetExceeded as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        session.refresh(profile)
        return TabularOntologyProfileRead.model_validate(profile)


# Column names indicating a row is an observation AT A TIME rather than a
# fact about a subject. Deliberately conservative: a false positive only
# changes a recommendation the operator can override, while a false negative
# silently discards history.
_TIME_COLUMN_HINTS = (
    "year",
    "season",
    "date",
    "timestamp",
    "period",
    "asof",
    "as_of",
    "month",
    "quarter",
    "snapshot",
    "observed",
    "effective",
)


def _looks_time_dependent(
    datatable: DataTable, distinct_identity: Optional[int], row_count: int
) -> bool:
    """True when rows repeat per subject AND a time-ish column exists."""
    if not distinct_identity or distinct_identity >= row_count:
        return False
    if row_count / max(1, distinct_identity) < 1.5:
        return False
    for column in getattr(datatable, "columns", None) or []:
        name = str((column or {}).get("name", "")).lower()
        if any(hint in name for hint in _TIME_COLUMN_HINTS):
            return True
    return False


def _connector_for_datatable(session, *, datatable: DataTable) -> Optional[ConnectorConfig]:
    """Resolve which connector (if any) created this DataTable.

    DataTable carries ``connector_config_id`` directly -- it's the
    canonical FK populated when a connector run produces the table.
    The previous version walked ``last_sync_summary['tables']`` but
    that JSON shape is connector-specific and frequently empty/wrong,
    so connector-fed tables (CoinGecko, Yahoo) silently fell through
    to the row_per_entity recommendation despite having a clear
    connector default.
    """
    if datatable.connector_config_id is None:
        return None
    return session.get(ConnectorConfig, datatable.connector_config_id)


def _connector_default_aggregation(connector: Optional[ConnectorConfig]) -> Optional[str]:
    """Look up the connector's ``DEFAULT_ENTITY_MODEL`` (declared on
    its Source class). Returns ``None`` when the connector is missing
    (uploaded CSV, no upstream) or its connector_type is unregistered.
    """
    if connector is None:
        return None
    try:
        source_cls = SourceRegistry.get(connector.connector_type)
    except Exception:  # noqa: BLE001
        return None
    default = getattr(source_cls, "DEFAULT_ENTITY_MODEL", None)
    if isinstance(default, str):
        return default
    return None


# Skip the COUNT(DISTINCT) for tables this large -- the scan can pin
# a worker for many seconds and the operator gets a useful answer
# without it (the choice card surfaces distinct_identity_count=null
# as "upper bound" copy via row_count). Admin-gated endpoint, but
# admins can also misclick and trigger a 100M-row scan.
_DISTINCT_COUNT_ROW_CEILING = 10_000_000


def _count_live_rows_and_distinct_identity(
    session, *, datatable: DataTable, identity_columns: list[str]
) -> tuple[Optional[int], Optional[int]]:
    """Return ``(live_row_count, distinct_identity_count)`` against the
    DataTable's live Parquet snapshot via DuckDB, in one round trip.

    Both values are ``None`` when the table has no live transaction,
    when the table exceeds ``_DISTINCT_COUNT_ROW_CEILING`` rows, or
    when DuckDB rejects the query. ``distinct_identity_count`` is
    additionally ``None`` when ``identity_columns`` is empty.

    We need the live row count because the cached
    ``DataTable.row_count`` can be stale -- a synced connector that
    appended rows since the last metadata bump will report a smaller
    row_count than the actual row count, which produces the absurd
    "predicted 443 entities for a 366-row table" scenario in the
    choice card. Querying both at once costs one DuckDB scan instead
    of two.
    """
    if (datatable.row_count or 0) > _DISTINCT_COUNT_ROW_CEILING:
        return None, None
    safe_cols: Optional[list[str]] = None
    if identity_columns:
        try:
            safe_cols = [validate_identifier(name, "identity column") for name in identity_columns]
        except ValueError as exc:
            logger.info(
                "aggregation-options: skipping distinct count for datatable=%s: %s",
                datatable.id,
                exc,
            )
            safe_cols = None
    if safe_cols is None:
        sql = "SELECT COUNT(*) AS n_rows, NULL AS n_identity FROM dt"
    else:
        select_list = ", ".join(f"dt.{quote_ident(c)}" for c in safe_cols)
        sql = f"SELECT COUNT(*) AS n_rows, COUNT(DISTINCT ({select_list})) AS n_identity FROM dt"  # nosec B608
    try:
        result = _query_datatable(session, datatable, sql)
    except NoLiveTransactionError:
        return None, None
    except DuckDBQueryError as exc:
        logger.warning(
            "aggregation-options: count query failed for datatable=%s: %s",
            datatable.id,
            exc,
        )
        return None, None
    if not result.rows:
        return 0, 0 if safe_cols else None
    row = result.rows[0]
    n_rows = row.get("n_rows")
    n_identity = row.get("n_identity")
    return (
        int(n_rows) if n_rows is not None else None,
        int(n_identity) if n_identity is not None else None,
    )


_AGGREGATION_LABELS: dict[str, tuple[str, str]] = {
    "row_per_entity": (
        "One entity per row",
        "Each row in the table becomes its own entity. Right when the "
        "table is a curated list of canonical things (companies, "
        "people) and rows don't repeat.",
    ),
    "latest_per_identity": (
        "Latest per identity",
        "Dedupe to one entity per identity tuple, keeping ONLY the most "
        "recent row's properties -- older rows' values are discarded. "
        "Right when you want a current-state snapshot and the history "
        "does not matter. If any mapped column's value depends on WHEN "
        "it was observed, choose Time-series instead.",
    ),
    "aggregate_per_identity": (
        "Aggregate per identity",
        "One entity per identity tuple while preserving every distinct "
        "relationship from the repeated source rows. Canonical properties are "
        "kept only when their non-blank observations agree; conflicts remain "
        "in the source evidence instead of being silently overwritten. Right "
        "for rosters, memberships, and other repeated non-temporal records.",
    ),
    "time_series": (
        "Time-series properties",
        "One entity per identity tuple whose properties are TIMELINES "
        "resolved from the source table at query time -- the full "
        "history is kept, not just the latest row. Right whenever a "
        "value changes over time (a title, rating, price, roster spot) "
        "or the table is a high-cardinality fact table. Timelines "
        "survive entity merges: a subject merged from several source "
        "keys keeps every key's history.",
    ),
}


@router.get(
    "/tables/{table_id}/ontology/aggregation-options",
    response_model=AggregationOptions,
)
def get_aggregation_options(
    table_id: uuid.UUID,
    identity_columns: list[str] = Query(
        default=[],
        description=(
            "Identity columns from the proposal. Repeat the param to "
            "pass multiple. Required to compute the dedup modes' "
            "predicted entity counts."
        ),
    ),
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> AggregationOptions:
    """Predict the consequence of each aggregation mode for this
    DataTable so the operator can pick with concrete numbers.
    """
    with get_session() as session:
        table, project = _table_or_404(session, table_id=table_id, user=user)

        column_names = {c.get("name") for c in (table.columns or []) if isinstance(c, dict)}
        for name in identity_columns:
            if name not in column_names:
                raise HTTPException(
                    status_code=400,
                    detail=f"identity column {name!r} is not on this DataTable.",
                )

        connector = _connector_for_datatable(session, datatable=table)
        connector_default = _connector_default_aggregation(connector)

        live_rows, distinct_identity = _count_live_rows_and_distinct_identity(
            session, datatable=table, identity_columns=identity_columns
        )

        # Prefer the live row count over DataTable.row_count: the
        # cached value is bumped only at metadata refresh time and
        # frequently lags actual row growth from the connector. When
        # DuckDB couldn't produce a live count (no live txn, table
        # over ceiling), fall back to the cached value.
        row_count = live_rows if live_rows is not None else (table.row_count or 0)
        # Dedup modes' predicted count: the distinct identity count
        # if we have it, otherwise upper-bounded by the row count.
        dedup_count = distinct_identity if distinct_identity is not None else row_count

        options: list[AggregationOption] = [
            AggregationOption(
                aggregation="row_per_entity",
                label=_AGGREGATION_LABELS["row_per_entity"][0],
                description=_AGGREGATION_LABELS["row_per_entity"][1],
                predicted_entity_count=row_count,
                required_fields=[],
            ),
            AggregationOption(
                aggregation="latest_per_identity",
                label=_AGGREGATION_LABELS["latest_per_identity"][0],
                description=_AGGREGATION_LABELS["latest_per_identity"][1],
                predicted_entity_count=dedup_count,
                required_fields=["latest_recency_column"],
            ),
            AggregationOption(
                aggregation="aggregate_per_identity",
                label=_AGGREGATION_LABELS["aggregate_per_identity"][0],
                description=_AGGREGATION_LABELS["aggregate_per_identity"][1],
                predicted_entity_count=dedup_count,
                required_fields=[],
            ),
            AggregationOption(
                aggregation="time_series",
                label=_AGGREGATION_LABELS["time_series"][0],
                description=_AGGREGATION_LABELS["time_series"][1],
                predicted_entity_count=dedup_count,
                required_fields=["time_series_properties"],
            ),
        ]

        if connector_default in {opt.aggregation for opt in options}:
            recommended = connector_default
            recommended_reason = (
                f"{connector.connector_type if connector else 'connector'} declares "
                f"{connector_default} as its natural model."
            )
        elif _looks_time_dependent(table, distinct_identity, row_count):
            # Rows repeating per subject PLUS a time-ish column means the
            # extra rows ARE the history. latest_per_identity keeps one and
            # discards the rest -- the most damaging default in this wizard.
            recommended = "time_series"
            recommended_reason = (
                "Rows repeat per identity and the table carries a time column, "
                "so the repeats are history. latest_per_identity would keep "
                "only the newest row and discard the rest."
            )
        elif distinct_identity is not None and distinct_identity < row_count:
            recommended = "aggregate_per_identity"
            recommended_reason = (
                "Rows repeat per identity without a trustworthy time column; aggregate "
                "the repeated records without discarding relationships or choosing an "
                "arbitrary latest snapshot."
            )
        else:
            recommended = "row_per_entity"
            recommended_reason = "Each source row represents a distinct entity."

        return AggregationOptions(
            row_count=row_count,
            distinct_identity_count=distinct_identity,
            options=options,
            recommended=recommended,
            recommended_reason=recommended_reason,
            connector_display_name=connector.display_name if connector else None,
        )
