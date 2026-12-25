"""Run-scoped source endpoint dimension for native relationship projection."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

from sqlalchemy import text

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.materialization.native_dimension_load import (
    load_dimension,
)
from backend.modules.ontology.tabular_mapping.materialization.native_operation import (
    NativeOperation,
    execute_native,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionStore,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import start_stage
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch

_PAGE = 5_000


class _ScratchIdentityUnavailable(RuntimeError):
    """The active checkpoint predates or violates the scratch identity contract."""


def create_source_entities(
    store: NativeReductionStore,
    *,
    scratch: RunScratch,
    mapping: TabularOntologyMapping,
    identity_columns: Sequence[str],
    row_filter_keys: Sequence[str],
    deduped_entity_source: bool,
    projection_envelope: ProjectionEnvelope,
    source_rows: RowSource,
) -> int:
    params = _scope_params(scratch, mapping, projection_envelope)
    can_use_scratch = set(identity_columns).isdisjoint(row_filter_keys)
    if can_use_scratch:
        try:
            items = _load_source_entities(
                store,
                scratch=scratch,
                statement=_scratch_identity_sql(deduped_entity_source),
                params=params,
                identity_columns=identity_columns,
                source_rows=source_rows,
                invalid_record_error=_ScratchIdentityUnavailable,
                query_stage="runtime.relationship_source_dimension_scratch_query_open",
            )
        except _ScratchIdentityUnavailable:
            execute_native(
                store,
                NativeOperation.SOURCE_DIMENSION_FALLBACK_RESET,
                "DROP TABLE IF EXISTS lodge_source_entities",
            )
        else:
            source_rows.record_event(
                "runtime.relationship_source_dimension_scratch_fastpath", items=items
            )
            return items
    source_rows.record_event("runtime.relationship_source_dimension_legacy_fallback", items=1)
    return _load_source_entities(
        store,
        scratch=scratch,
        statement=_legacy_identity_sql(deduped_entity_source),
        params=params,
        identity_columns=identity_columns,
        source_rows=source_rows,
        invalid_record_error=RuntimeError,
        query_stage="runtime.relationship_source_dimension_legacy_query_open",
    )


def _load_source_entities(
    store: NativeReductionStore,
    *,
    scratch: RunScratch,
    statement: str,
    params: dict[str, Any],
    identity_columns: Sequence[str],
    source_rows: RowSource,
    invalid_record_error: type[RuntimeError],
    query_stage: str,
) -> int:
    query_started = start_stage()
    result = scratch.session.execute(
        text(statement).execution_options(stream_results=True, yield_per=_PAGE), params
    )
    try:
        rows = result.yield_per(_PAGE)
        source_rows.record_runtime(query_stage, query_started, items=1)
        records = _source_records(
            rows,
            identity_columns=identity_columns,
            source_rows=source_rows,
            invalid_record_error=invalid_record_error,
        )
        items, _encoded_bytes = load_dimension(
            store,
            "lodge_source_entities",
            records,
            typed_columns=identity_columns,
            text_columns=("row_key", "source_entity_id"),
            source_rows=source_rows,
            runtime_prefix="runtime.relationship_source_dimension",
            invalid_record_error=invalid_record_error,
        )
        return items
    finally:
        result.close()


def _source_records(
    rows: Any,
    *,
    identity_columns: Sequence[str],
    source_rows: RowSource,
    invalid_record_error: type[RuntimeError],
) -> Iterator[dict[str, Any]]:
    while True:
        fetch_started = start_stage()
        raw_page = rows.fetchmany(_PAGE)
        page: list[dict[str, Any]] = []
        for row_key, entity_id, identities in raw_page:
            if not isinstance(identities, dict) or any(
                column not in identities for column in identity_columns
            ):
                raise invalid_record_error(
                    "native source endpoint identity payload is missing or malformed"
                )
            page.append(
                {
                    **{column: identities[column] for column in identity_columns},
                    "row_key": row_key,
                    "source_entity_id": str(entity_id),
                }
            )
        source_rows.record_runtime(
            "runtime.relationship_source_dimension_pg_fetch_convert",
            fetch_started,
            items=len(page),
        )
        if not raw_page:
            return
        yield from page


def _scope_params(
    scratch: RunScratch,
    mapping: TabularOntologyMapping,
    envelope: ProjectionEnvelope,
) -> dict[str, Any]:
    return {
        "run_id": scratch.run_id,
        "generation": scratch.generation,
        "datatable_id": mapping.datatable_id,
        "mapping_id": mapping.id,
        "project_id": envelope.project_id,
        "tenant_id": envelope.tenant_id,
        "project_branch_id": envelope.project_branch_id,
    }


def _run_scope_sql() -> str:
    return f"""
      AND run.mapping_id = :mapping_id
      AND run.datatable_id = :datatable_id
      AND run.project_id = :project_id
      AND run.tenant_id IS NOT DISTINCT FROM :tenant_id
      AND {
        same_scope_sql(
            "run.project_branch_id",
            ":project_branch_id",
            left_table="tabular_ontology_materialization_runs",
        )
    }
    """


def _selected_scratch_sql(deduped_entity_source: bool, *, selected_value: str) -> str:
    if deduped_entity_source:
        return f"""
            SELECT active.row_key, active.entity_id, {selected_value}
            FROM tabular_materialization_run_entities active
            JOIN tabular_ontology_materialization_runs run ON run.id = active.run_id
            WHERE active.run_id = :run_id AND active.generation = :generation
              {_run_scope_sql()}
        """
    return f"""
        SELECT DISTINCT ON (active.row_key)
               active.ordinal, active.row_key, active.entity_id, {selected_value}
        FROM tabular_materialization_run_entities active
        JOIN tabular_ontology_materialization_runs run ON run.id = active.run_id
        WHERE active.run_id = :run_id AND active.generation = :generation
          {_run_scope_sql()}
        ORDER BY active.row_key, active.ordinal DESC
    """


def _scratch_identity_sql(deduped_entity_source: bool) -> str:
    selected = _selected_scratch_sql(
        deduped_entity_source,
        selected_value="active.identity_filter identities",
    )
    return f"""
        WITH selected AS MATERIALIZED ({selected})
        SELECT selected.row_key, selected.entity_id, selected.identities
        FROM selected
        JOIN entities entity ON entity.id = selected.entity_id
        WHERE entity.project_id = :project_id
          AND entity.tenant_id IS NOT DISTINCT FROM :tenant_id
    """


def _legacy_identity_sql(deduped_entity_source: bool) -> str:
    selected = _selected_scratch_sql(deduped_entity_source, selected_value="active.contribution_id")
    return f"""
        WITH selected AS MATERIALIZED ({selected})
        SELECT selected.row_key, selected.entity_id, contribution.identity_values
        FROM selected
        JOIN entity_tabular_contributions contribution
          ON contribution.id = selected.contribution_id
        JOIN entities entity ON entity.id = selected.entity_id
        WHERE contribution.datatable_id = :datatable_id
          AND contribution.mapping_id = :mapping_id
          AND contribution.project_id = :project_id
          AND contribution.tenant_id IS NOT DISTINCT FROM :tenant_id
          AND {
        same_scope_sql(
            "contribution.project_branch_id",
            ":project_branch_id",
            left_table="entity_tabular_contributions",
        )
    }
          AND entity.project_id = :project_id
          AND entity.tenant_id IS NOT DISTINCT FROM :tenant_id
    """


__all__ = ["create_source_entities"]
