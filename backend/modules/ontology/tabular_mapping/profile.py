"""Profiling and generic proposal heuristics for tabular ontology mappings."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.security.sql_safety import quote_ident, validate_identifier
from backend.core.tables.duckdb import DuckDBQueryError, DuckDBSession, open_duckdb_arrow_session
from backend.core.tables.storage.tiered_read import TieredReadError
from backend.models.base import utcnow
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyProfile
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.tabular_mapping.common import (
    _is_lodge_metadata_column,
    _json_hash,
    _slug,
    _tenant_filter,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.profile_columns import (
    _candidate_keys,
    reconcile_sampled_column_types,
)
from backend.modules.ontology.tabular_mapping.profile_columns import (
    column_profile_from_stats as _column_profile_from_stats,
)
from backend.modules.ontology.tabular_mapping.profile_columns import (
    profile_property_type as _profile_property_type,  # noqa: F401
)
from backend.modules.ontology.tabular_mapping.profile_identity import (
    _choose_identity as _choose_identity,
)
from backend.modules.ontology.tabular_mapping.profile_identity import (
    _choose_name_column as _choose_name_column,
)
from backend.modules.ontology.tabular_mapping.profile_identity import (
    _looks_like_timestamp as _looks_like_timestamp,
)
from backend.modules.quality.column_stats import (
    MAX_SAMPLE_CELLS,
    MAX_SAMPLE_ROWS,
    ColumnStatistics,
    ColumnStatsError,
    TableSampleBudgetExceeded,
    read_datatable_sample,
    sampled_column_statistics,
    validate_sample_limit,
)
from backend.modules.quality.column_stats_referential import ref_aggregate_sql

logger = logging.getLogger(__name__)


def _latest_profile(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> TabularOntologyProfile | None:
    stmt = (
        select(TabularOntologyProfile)
        .where(col(TabularOntologyProfile.datatable_id) == datatable_id)
        .order_by(col(TabularOntologyProfile.captured_at).desc())
        .limit(1)
    )
    stmt = _tenant_filter(stmt, TabularOntologyProfile, tenant_id)
    return session.scalars(stmt).one_or_none()


def latest_tabular_profile(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
) -> TabularOntologyProfile | None:
    return _latest_profile(session, datatable_id=datatable.id, tenant_id=tenant_id)


def _relation_name(source_col: str, target_name: str) -> str:
    stem = source_col[:-3] if source_col.lower().endswith("_id") else source_col
    target = _slug(target_name)
    if stem and stem != target:
        return f"references_{target}"[:64]
    return f"belongs_to_{target}"[:64]


def _project_tables(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    exclude_id: uuid.UUID,
) -> list[DataTable]:
    stmt = select(DataTable).where(col(DataTable.project_id) == project_id)
    stmt = stmt.where(col(DataTable.id) != exclude_id)
    stmt = stmt.where(col(DataTable.archived_at).is_(None))
    if tenant_id is None:
        stmt = stmt.where(col(DataTable.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(DataTable.tenant_id) == tenant_id)
    return list(session.scalars(stmt).all())


# Cells (rows x columns) read from a table to profile it: about 400 MB of
# decoded Arrow at the wide end. A 689-column table samples ~7,000 rows, a
# 134-column one ~37,000. Null and distinct rates stay meaningful, and a
# 1,591-file table decodes a few dozen files instead of every file once per
# column.
# Relationship discovery reads a sample of each other project table it
# considers; this bounds that work for projects with hundreds of tables.
PROFILE_MAX_RELATIONSHIP_TARGETS = 25
# Recorded on a profile whose creator skipped relationship discovery, so a
# later caller that needs candidates refreshes instead of reading "none".
RELATIONSHIP_DISCOVERY_SKIPPED = "relationship discovery skipped"


def sample_is_complete(sample_rows: int, *, row_cap: int, declared_rows: int | None) -> bool:
    """Whether a capped read returned the whole table.

    The read stopped short of the cap, or the declared row count is known
    and the sample reached it. An unknown or zero declared count is not
    evidence of completeness: it is the default for a table whose metadata
    has not caught up, and a truncated prefix must never pass as the table.
    """

    if sample_rows < row_cap:
        return True
    return bool(declared_rows) and sample_rows >= int(declared_rows or 0)


def profile_sample_rows(datatable: DataTable) -> int:
    column_count = max(1, len(datatable.columns or []))
    budgeted_rows = MAX_SAMPLE_CELLS // column_count
    if budgeted_rows < 1:
        raise TableSampleBudgetExceeded("table is too wide for the sample cell budget")
    return min(MAX_SAMPLE_ROWS, budgeted_rows)


def _empty_column_statistics(column_name: str) -> ColumnStatistics:
    return ColumnStatistics(
        column_name=column_name,
        data_source="transaction",
        row_count=0,
        non_null_count=0,
        null_count=0,
        distinct_non_null_count=0,
        duplicate_non_null_count=0,
        min_value=None,
        max_value=None,
        sample_values=[],
        duplicate_value_sample=[],
    )


def _candidate_relationships(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    column_profiles: list[dict[str, Any]],
    duck: DuckDBSession,
) -> list[dict[str, Any]]:
    """Foreign-key candidates for the ``_id`` columns of the profiled sample.

    Each target table is sampled once. Coverage (the share of sampled source
    keys present in the target) is only reported when the target sample is
    the whole target; against a truncated target it would read as a low
    score for a real key, so those candidates carry the name evidence alone.
    """

    id_columns = [
        (str(c["name"]), c) for c in column_profiles if str(c["name"]).lower().endswith("_id")
    ]
    if not id_columns:
        return []
    targets = _project_tables(
        session,
        project_id=datatable.project_id,
        tenant_id=tenant_id,
        exclude_id=datatable.id,
    )
    target_keys: dict[uuid.UUID, list[str]] = {}
    for target in targets:
        latest = latest_tabular_profile(session, datatable=target, tenant_id=tenant_id)
        columns = [
            key["columns"][0]
            for key in (latest.candidate_keys if latest is not None else [])
            if isinstance(key, dict)
            and isinstance(key.get("columns"), list)
            and len(key["columns"]) == 1
            and isinstance(key["columns"][0], str)
        ]
        target_keys[target.id] = [c for c in columns if _safe_column_name(c)]
    # alias -> whether the registered sample is the whole table; None when
    # the table could not be read.
    registered: dict[str, bool | None] = {}

    def register(target: DataTable) -> bool | None:
        alias = target.pg_table_name
        if alias in registered:
            return registered[alias]
        if sum(1 for complete in registered.values() if complete is not None) >= (
            PROFILE_MAX_RELATIONSHIP_TARGETS
        ):
            return None
        row_cap = profile_sample_rows(target)
        try:
            sample = read_datatable_sample(session, target, row_cap=row_cap)
            if not sample.num_rows:
                # Nothing to reference, and an empty native table has no
                # columns for DuckDB to register.
                raise ColumnStatsError("table has no rows")
            duck.register_arrow(alias, sample)
        except (ColumnStatsError, TieredReadError, DuckDBQueryError) as exc:
            logger.info("Skipping FK target %s: %s", target.id, exc)
            registered[alias] = None
            return None
        registered[alias] = sample_is_complete(
            sample.num_rows, row_cap=row_cap, declared_rows=target.row_count
        )
        return registered[alias]

    def coverage(source_col: str, target_alias: str, target_col: str) -> float:
        row = duck.query(
            ref_aggregate_sql(
                quote_ident(datatable.pg_table_name),
                quote_ident(source_col),
                quote_ident(target_alias),
                quote_ident(target_col),
            )
        ).rows[0]
        checked = max(1, int(row["checked_row_count"] or 0))
        return 1 - int(row["missing_row_count"] or 0) / checked

    candidates: list[dict[str, Any]] = []
    for source_col, profile in id_columns:
        for target in targets:
            target_key_columns = target_keys[target.id] or [
                c["name"]
                for c in target.columns or []
                if isinstance(c, dict)
                and isinstance(c.get("name"), str)
                and c["name"].lower() in {"id", source_col.lower()}
                and _safe_column_name(c["name"])
            ]
            if not target_key_columns:
                continue
            complete = register(target)
            if complete is None:
                continue
            target_display_key = target.display_name.lower().replace(" ", "_")
            for target_col in target_key_columns:
                name_score = 0.35 if target_col.lower() == source_col.lower() else 0.0
                if source_col.lower().replace("_id", "") in target_display_key:
                    name_score += 0.25
                covered: float | None = None
                if complete:
                    try:
                        covered = coverage(source_col, target.pg_table_name, target_col)
                    except DuckDBQueryError as exc:
                        logger.info(
                            "Skipping FK candidate %s.%s -> %s.%s: %s",
                            datatable.id,
                            source_col,
                            target.id,
                            target_col,
                            exc,
                        )
                        continue
                score = name_score + (0.55 * covered if covered is not None else 0.0)
                if score >= 0.55:
                    candidates.append(
                        {
                            "source_table_id": str(datatable.id),
                            "source_column": source_col,
                            "target_table_id": str(target.id),
                            "target_column": target_col,
                            "relationship_type": _relation_name(source_col, target.display_name),
                            "target_display_name": target.display_name,
                            "score": round(min(score, 0.98), 3),
                            "coverage": round(covered, 3) if covered is not None else None,
                            "source_distinct": profile.get("distinct_non_null_count"),
                        }
                    )
    candidates.sort(key=lambda c: (-float(c["score"]), c["source_column"]))
    return candidates[:20]


def _safe_column_name(name: str) -> bool:
    try:
        validate_identifier(name, "column name")
    except ValueError:
        return False
    return True


def profile_datatable_for_ontology(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    sample_limit: int = 20,
    discover_relationships: bool = True,
) -> TabularOntologyProfile:
    """Create a compact ontology profile for one DataTable snapshot.

    Reads one bounded sample of the table and answers every column from it;
    relationship discovery samples each other project table once. Column
    counts and rates describe the sample; ``row_count`` is the table's.
    ``discover_relationships`` is off for operator-authored mappings, which
    declare their relationships; the profile records that it was skipped.
    """

    validate_sample_limit(sample_limit)
    row_cap = profile_sample_rows(datatable)
    warnings: list[str] = []
    columns_by_name: dict[str, dict[str, Any]] = {}
    for column in datatable.columns or []:
        if not isinstance(column, dict):
            continue
        name = column.get("name")
        if not isinstance(name, str):
            warnings.append(f"ignored non-string column entry: {column!r}")
            continue
        if _is_lodge_metadata_column(name):
            continue
        if not _safe_column_name(name):
            warnings.append(f"{name}: not a usable column name")
            continue
        columns_by_name[name] = column
    relationships: list[dict[str, Any]] = []
    stats: dict[str, ColumnStatistics] = {}
    sample_row_count = 0
    try:
        sample = read_datatable_sample(session, datatable, row_cap=row_cap)
    except TableSampleBudgetExceeded:
        raise
    except (ColumnStatsError, TieredReadError) as exc:
        warnings.append(f"sample: {exc}")
        sample = None
    # An empty native table reads back as an Arrow table with no columns at
    # all, which DuckDB refuses to register. Zero rows have no statistics or
    # relationships to discover; the declared schema below still profiles.
    if sample is not None and sample.num_rows:
        sample_row_count = sample.num_rows
        columns_by_name, type_warnings = reconcile_sampled_column_types(
            columns_by_name, sample, datatable.schema_overrides
        )
        warnings.extend(type_warnings)
        present: list[str] = []
        for name in columns_by_name:
            if name in sample.column_names:
                present.append(name)
            else:
                warnings.append(f"{name}: not present in the table's data files")
        with open_duckdb_arrow_session(datatable.pg_table_name, sample) as duck:
            try:
                sampled = sampled_column_statistics(
                    duck,
                    alias=datatable.pg_table_name,
                    column_names=present,
                    sample_limit=sample_limit,
                )
                stats = sampled.stats
                warnings.extend(f"{name}: {error}" for name, error in sampled.errors.items())
            except ColumnStatsError as exc:
                warnings.append(str(exc))
            column_profiles = _column_profiles(columns_by_name, stats)
            if discover_relationships:
                relationships = _candidate_relationships(
                    session,
                    datatable=datatable,
                    tenant_id=tenant_id,
                    column_profiles=column_profiles,
                    duck=duck,
                )
    # Every registered column keeps a profile entry: a column absent from
    # the data files, or a table with no readable rows, still has a schema
    # to propose mappings from.
    column_profiles = _column_profiles(columns_by_name, stats)
    if not discover_relationships:
        warnings.append(RELATIONSHIP_DISCOVERY_SKIPPED)
    row_count = int(datatable.row_count or sample_row_count)
    keys = _candidate_keys(
        column_profiles,
        sample_row_count,
        sampled=not sample_is_complete(
            sample_row_count, row_cap=row_cap, declared_rows=datatable.row_count
        ),
    )
    schema_fp = schema_fingerprint(datatable)
    profile_payload = {
        "schema_fingerprint": schema_fp,
        "columns": column_profiles,
        "candidate_keys": keys,
        "candidate_relationships": relationships,
        "warnings": warnings,
        "sample_row_count": sample_row_count,
    }
    profile = TabularOntologyProfile(
        tenant_id=tenant_id,
        project_id=datatable.project_id,
        datatable_id=datatable.id,
        source_transaction_id=datatable.live_transaction_id,
        schema_fingerprint=schema_fp,
        profile_fingerprint=_json_hash(profile_payload),
        row_count=row_count,
        column_profiles=column_profiles,
        candidate_keys=keys,
        candidate_relationships=relationships,
        glossary_matches=[],
        warnings=warnings,
        captured_at=utcnow(),
    )
    session.add(profile)
    session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=tenant_id,
            verb="ontology.tabular.profiled",
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=datatable.id,
            project_id=datatable.project_id,
            payload={
                "profile_id": str(profile.id),
                "schema_fingerprint": schema_fp,
                "column_count": len(column_profiles),
                "sample_row_count": sample_row_count,
                "candidate_key_count": len(keys),
                "candidate_relationship_count": len(relationships),
            },
        ),
    )
    return profile


def _column_profiles(
    columns_by_name: dict[str, dict[str, Any]], stats: dict[str, ColumnStatistics]
) -> list[dict[str, Any]]:
    return [
        _column_profile_from_stats(column, stats.get(name, _empty_column_statistics(name)))
        for name, column in columns_by_name.items()
    ]


def relationship_discovery_was_skipped(profile: TabularOntologyProfile) -> bool:
    return RELATIONSHIP_DISCOVERY_SKIPPED in (profile.warnings or [])


def _existing_entity_type_names(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> set[str]:
    stmt = select(EntityTypeDefinition.name)
    if tenant_id is None:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTypeDefinition.tenant_id) == tenant_id)
    stmt = stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    stmt = stmt.where(col(EntityTypeDefinition.deprecated_at).is_(None))
    return {str(v) for v in session.scalars(stmt).all()}
