"""High-volume time-series reference persistence for tabular mappings."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, text
from sqlmodel import Session, col, select

from backend.core.io.postgres_copy import copy_insert_mapping_rows
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    exact_branch_scope_clause,
)
from backend.core.ontology.branch_visibility import (
    owned_by_clause,
    same_scope_sql,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunEntity
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation, _json_safe
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope
from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_filter_key
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    add_stage_sample,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    definition_fingerprint as _definition_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_contract import (
    property_signature as _property_signature,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_sql import (
    time_series_definition_gc_statement,
    time_series_definition_insert_statement,
    time_series_source_ref_coverage_statement,
    time_series_source_ref_finalize_statement,
    time_series_source_ref_stale_delete_statement,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_sqlite import (
    finalize_sources_sqlite,
)

_PROPERTY_STAGE_TABLE = "_ts_ref_properties"
_CONNECTION_STAGE_INFO_KEY = "lodge.time_series_ref_stage"


@dataclass(slots=True)
class _LocalTimeSeriesScratch:
    """Connection-local stand-in for the PostgreSQL run scratch generation."""

    generation: uuid.UUID = field(default_factory=uuid.uuid4)


@dataclass(slots=True)
class TimeSeriesRefStage:
    """Cross-commit durable active-key state for one run."""

    scratch: RunScratch | _LocalTimeSeriesScratch
    stage_id: uuid.UUID = field(default_factory=uuid.uuid4)
    definition_fingerprint: str | None = None
    affected_scope: AffectedRowScope | None = None
    source_count: int | None = None
    definition_count: int | None = None
    sqlite_active_entities: dict[tuple[uuid.UUID, str], dict[str, Any]] | None = None


def clear_time_series_property_refs(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
) -> None:
    cleanup = delete(EntityTimeSeriesPropertyRef).where(
        col(EntityTimeSeriesPropertyRef.mapping_id) == mapping.id,
        exact_branch_scope_clause(EntityTimeSeriesPropertyRef),
    )
    if tenant_id is None:
        cleanup = cleanup.where(col(EntityTimeSeriesPropertyRef.tenant_id).is_(None))
    else:
        cleanup = cleanup.where(col(EntityTimeSeriesPropertyRef.tenant_id) == tenant_id)
    session.execute(cleanup)


def prepare_time_series_property_ref_stage(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    scratch: RunScratch | None = None,
    affected_scope: AffectedRowScope | None = None,
    validation: MappingValidation | None = None,
    stage_timings_sec: dict[str, float] | None = None,
) -> TimeSeriesRefStage | None:
    """Create reusable connection-local definition staging for one run."""

    if affected_scope is not None and session.get_bind().dialect.name != "postgresql":
        raise ValueError("incremental time-series cleanup requires PostgreSQL scratch")
    if session.get_bind().dialect.name != "postgresql":
        return TimeSeriesRefStage(
            scratch=_LocalTimeSeriesScratch(),
            sqlite_active_entities={},
        )
    if scratch is None:
        raise RuntimeError("time-series source refs require durable run scratch")
    stage = TimeSeriesRefStage(scratch=scratch, affected_scope=affected_scope)
    if session.get_bind().dialect.name == "postgresql":
        _ensure_stage_tables(
            session,
            properties=(validation.time_series_properties if validation is not None else []),
            stage=stage,
            stage_timings_sec=stage_timings_sec,
        )
    return stage


def _ensure_stage_tables(
    session: Session,
    *,
    properties: list[dict[str, Any]],
    stage: TimeSeriesRefStage,
    stage_timings_sec: dict[str, float] | None,
) -> None:
    """Ensure this physical connection has this run's temporary tables."""

    connection = session.connection()
    signature = _property_signature(properties) if properties else None
    raw_state = connection.info.get(_CONNECTION_STAGE_INFO_KEY)
    state = raw_state if isinstance(raw_state, tuple) and len(raw_state) == 2 else None
    same_stage = state is not None and state[0] == stage.stage_id
    cached_signature = state[1] if state is not None else None
    signature_changed = not same_stage or cached_signature != signature
    if signature_changed:
        _prepare_property_stage_table(
            session,
            properties=properties,
            stage_timings_sec=stage_timings_sec,
        )
    if signature_changed:
        connection.info[_CONNECTION_STAGE_INFO_KEY] = (stage.stage_id, signature)


def write_time_series_property_refs_batch(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    materialized_entities: list[tuple[uuid.UUID, dict[str, Any]]],
    stage: TimeSeriesRefStage | None,
    stage_timings_sec: dict[str, float] | None = None,
) -> None:
    """Record no per-property rows; durable source buckets are finalized once."""

    if validation.aggregation != "time_series":
        return
    properties = list(validation.time_series_properties)
    if not properties or not materialized_entities:
        return
    if stage is None:
        if session.get_bind().dialect.name == "postgresql":
            raise RuntimeError("PostgreSQL time-series refs require a prepared staging table")
        return
    if session.get_bind().dialect.name == "postgresql":
        _ensure_stage_tables(
            session,
            properties=properties,
            stage=stage,
            stage_timings_sec=stage_timings_sec,
        )
    else:
        assert stage.sqlite_active_entities is not None
        for entity_id, identities in materialized_entities:
            identity_filter = {
                key: _json_safe(value)
                for key, value in {**identities, **validation.row_filter}.items()
            }
            stage.sqlite_active_entities[(entity_id, _identity_filter_key(identity_filter))] = (
                identity_filter
            )
    _record(
        stage_timings_sec,
        "time_series_source_refs.deferred_to_finalize",
        start_stage(),
        items=len(materialized_entities),
    )


def finalize_time_series_property_ref_stage(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    stage: TimeSeriesRefStage | None,
    stage_timings_sec: dict[str, float] | None = None,
) -> None:
    """Publish normalized source buckets and their pinned definitions once."""

    if stage is None:
        return
    missing_identity_count = session.scalar(
        text(
            "SELECT count(*) FROM tabular_materialization_run_entities "
            "WHERE run_id = :run_id AND generation = :scratch_generation "
            "AND (identity_filter_key IS NULL OR identity_filter IS NULL)"
        ),
        {"run_id": run.id, "scratch_generation": stage.scratch.generation},
    )
    if missing_identity_count:
        raise RuntimeError(
            "time-series ref finalization requires identity filters in the run ledger; "
            "restart this materialization from a fresh generation"
        )
    definition_fingerprint = _definition_fingerprint(validation.time_series_properties)
    stage.definition_fingerprint = definition_fingerprint
    stage.definition_count = len(validation.time_series_properties)
    params = {
        "tenant_id": tenant_id,
        "project_id": mapping.project_id,
        "project_branch_id": current_project_branch_id(),
        "mapping_id": mapping.id,
        "run_id": run.id,
        "datatable_id": datatable.id,
        "scratch_generation": stage.scratch.generation,
        "definition_fingerprint": definition_fingerprint,
    }
    if session.get_bind().dialect.name != "postgresql":
        merge_started = start_stage()
        active_group_count = _active_source_count(session, run, stage)
        finalize_sources_sqlite(
            session,
            mapping=mapping,
            datatable=datatable,
            run=run,
            validation=validation,
            tenant_id=tenant_id,
            stage=stage,
            definition_fingerprint=definition_fingerprint,
        )
        _record(
            stage_timings_sec,
            "time_series_source_refs.sql_merge_sources",
            merge_started,
            items=active_group_count,
        )
        return

    definition_started = start_stage()
    definition_result = session.execute(time_series_definition_insert_statement(), params)
    _record(
        stage_timings_sec,
        "time_series_source_refs.publish_definitions",
        definition_started,
        items=max(0, int(getattr(definition_result, "rowcount", 0) or 0)),
    )
    merge_started = start_stage()
    merge_result = session.execute(time_series_source_ref_finalize_statement(), params)
    counts = merge_result.one()
    active_group_count = int(counts.candidate_count or 0)
    _record(
        stage_timings_sec,
        "time_series_source_refs.sql_merge_sources",
        merge_started,
        items=active_group_count,
    )
    started = start_stage()
    if stage.affected_scope is not None:
        params.update(stage.affected_scope.params())
    delete_result = session.execute(
        time_series_source_ref_stale_delete_statement(affected_scope=stage.affected_scope), params
    )
    _record(
        stage_timings_sec,
        "time_series_source_refs.sql_delete_stale",
        started,
        items=max(0, int(getattr(delete_result, "rowcount", 0) or 0)),
    )
    stage.source_count = active_group_count
    if stage.affected_scope is not None:
        stage.source_count = int(
            session.execute(
                text(
                    "SELECT count(*) FROM entity_timeseries_source_refs "
                    "WHERE mapping_id=:mapping_id "
                    "AND project_id=:project_id AND tenant_id IS NOT DISTINCT FROM :tenant_id "
                    "AND "
                    + same_scope_sql(
                        "project_branch_id",
                        ":project_branch_id",
                        left_table="entity_timeseries_source_refs",
                    )
                ),
                params,
            ).scalar_one()
        )
    session.execute(text(f"DROP TABLE IF EXISTS {_PROPERTY_STAGE_TABLE}"))  # noqa: S608
    session.connection().info.pop(_CONNECTION_STAGE_INFO_KEY, None)


def _record(
    stage_timings_sec: dict[str, float] | None,
    stage: str,
    started_at: float,
    *,
    cpu_started: float | None = None,
    items: int | None = None,
) -> None:
    if stage_timings_sec is None:
        return
    add_stage_sample(stage_timings_sec, stage, started_at, cpu_started_at=cpu_started, items=items)


def _prepare_property_stage_table(
    session: Session,
    *,
    properties: list[dict[str, Any]],
    stage_timings_sec: dict[str, float] | None,
) -> None:
    started = start_stage()
    session.execute(
        text(
            f"CREATE TEMPORARY TABLE IF NOT EXISTS {_PROPERTY_STAGE_TABLE} ("  # noqa: S608
            "property_ordinal integer PRIMARY KEY, property_name text UNIQUE NOT NULL, "
            "timestamp_column text NOT NULL, "
            "value_column text NOT NULL, value_type text NOT NULL, shadow text NOT NULL) "
            "ON COMMIT PRESERVE ROWS"
        )
    )
    session.execute(text(f"TRUNCATE {_PROPERTY_STAGE_TABLE}"))  # noqa: S608
    copy_insert_mapping_rows(
        session,
        table_name=_PROPERTY_STAGE_TABLE,
        column_names=(
            "property_ordinal",
            "property_name",
            "timestamp_column",
            "value_column",
            "value_type",
            "shadow",
        ),
        rows=(
            {
                "property_ordinal": ordinal,
                "property_name": str(prop["property"]),
                "timestamp_column": str(prop["timestamp_column"]),
                "value_column": str(prop["value_column"]),
                "value_type": str(prop["value_type"]),
                "shadow": str(prop.get("shadow") or "latest"),
            }
            for ordinal, prop in enumerate(properties)
        ),
    )
    session.execute(text(f"ANALYZE {_PROPERTY_STAGE_TABLE}"))  # noqa: S608
    _record(
        stage_timings_sec,
        "time_series_property_refs.stage_properties",
        started,
        items=len(properties),
    )


def _active_source_count(
    session: Session,
    run: TabularOntologyMaterializationRun,
    stage: TimeSeriesRefStage,
) -> int:
    if stage.sqlite_active_entities is not None:
        return len(stage.sqlite_active_entities)
    rows = session.exec(
        select(
            TabularMaterializationRunEntity.entity_id,
            TabularMaterializationRunEntity.identity_filter_key,
        ).where(
            TabularMaterializationRunEntity.run_id == run.id,
            TabularMaterializationRunEntity.generation == stage.scratch.generation,
            col(TabularMaterializationRunEntity.identity_filter_key).is_not(None),
            col(TabularMaterializationRunEntity.identity_filter).is_not(None),
        )
    ).all()
    return len({(row[0], row[1]) for row in rows})


def publish_time_series_source_ref_coverage(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    run: TabularOntologyMaterializationRun,
    tenant_id: uuid.UUID | None,
    stage: TimeSeriesRefStage | None,
    stage_timings_sec: dict[str, float] | None = None,
) -> None:
    """Activate source staging only after the complete run succeeds."""

    if (
        stage is None
        or stage.definition_fingerprint is None
        or stage.source_count is None
        or stage.definition_count is None
    ):
        return
    project_branch_id = current_project_branch_id()
    params = {
        "tenant_id": tenant_id,
        "project_id": mapping.project_id,
        "project_branch_id": project_branch_id,
        "mapping_id": mapping.id,
        "run_id": run.id,
        "definition_fingerprint": stage.definition_fingerprint,
        "source_count": stage.source_count,
        "definition_count": stage.definition_count,
    }
    started = start_stage()
    if session.get_bind().dialect.name == "postgresql":
        result = session.execute(time_series_source_ref_coverage_statement(), params)
        affected = max(0, int(getattr(result, "rowcount", 0) or 0))
    else:
        coverage = session.exec(
            select(EntityTimeSeriesSourceRefCoverage).where(
                EntityTimeSeriesSourceRefCoverage.mapping_id == mapping.id,
                owned_by_clause(EntityTimeSeriesSourceRefCoverage, project_branch_id),
                (
                    col(EntityTimeSeriesSourceRefCoverage.tenant_id).is_(None)
                    if tenant_id is None
                    else EntityTimeSeriesSourceRefCoverage.tenant_id == tenant_id
                ),
            )
        ).first()
        if coverage is None:
            session.add(
                EntityTimeSeriesSourceRefCoverage(
                    tenant_id=tenant_id,
                    project_id=mapping.project_id,
                    project_branch_id=project_branch_id,
                    mapping_id=mapping.id,
                    materialization_run_id=run.id,
                    definition_fingerprint=stage.definition_fingerprint,
                    source_count=stage.source_count,
                    definition_count=stage.definition_count,
                )
            )
        else:
            coverage.materialization_run_id = run.id
            coverage.definition_fingerprint = stage.definition_fingerprint
            coverage.source_count = stage.source_count
            coverage.definition_count = stage.definition_count
        session.flush()
        affected = 1
    _record(
        stage_timings_sec,
        "time_series_source_refs.publish_coverage",
        started,
        items=affected,
    )
    gc_started = start_stage()
    if session.get_bind().dialect.name == "postgresql":
        result = session.execute(time_series_definition_gc_statement(), params)
    else:
        gc_statement = delete(EntityTimeSeriesPropertyDefinition).where(
            col(EntityTimeSeriesPropertyDefinition.mapping_id) == mapping.id,
            col(EntityTimeSeriesPropertyDefinition.project_id) == mapping.project_id,
            col(EntityTimeSeriesPropertyDefinition.definition_fingerprint)
            != stage.definition_fingerprint,
        )
        gc_statement = gc_statement.where(
            owned_by_clause(EntityTimeSeriesPropertyDefinition, project_branch_id),
            (
                col(EntityTimeSeriesPropertyDefinition.tenant_id).is_(None)
                if tenant_id is None
                else col(EntityTimeSeriesPropertyDefinition.tenant_id) == tenant_id
            ),
        )
        result = session.execute(gc_statement)
    _record(
        stage_timings_sec,
        "time_series_source_refs.gc_definitions",
        gc_started,
        items=max(0, int(getattr(result, "rowcount", 0) or 0)),
    )
