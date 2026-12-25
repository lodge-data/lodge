"""Row preparation for tabular ontology materialization."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.materialization.aggregate import (
    aggregate_row_source,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _dedupe_latest_per_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.provenance import _fail_run
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)


def prepare_materialization_rows(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    validation: Any,
    rows: RowSource,
    deferred_terminal_state: MaterializationTerminalState | None = None,
) -> RowSource | TabularOntologyMaterializationRun:
    if validation.aggregation == "row_per_entity":
        if INTERNAL_ROW_ID_COLUMN in validation.identity_columns or rows.count <= 1:
            return rows
        return _dedupe_latest_per_identity(
            rows,
            identity_columns=validation.identity_columns,
            recency_column=None,
            prefer_last=True,
            preserve_invalid_rows=not validation.allow_blank_identity_values,
            preserve_source_values=True,
        )
    if validation.aggregation == "latest_per_identity":
        if not validation.latest_recency_column:
            return _fail_run(
                session,
                run,
                "latest_per_identity invariant violated: "
                "latest_recency_column is empty after validation. "
                "The mapping_config may have bypassed "
                "validate_tabular_ontology_mapping -- re-approve "
                "the proposal to repair.",
                deferred_terminal_state=deferred_terminal_state,
            )
        return _dedupe_latest_per_identity(
            rows,
            identity_columns=validation.identity_columns,
            recency_column=validation.latest_recency_column,
        )
    if validation.aggregation == "time_series":
        if not validation.time_series_properties:
            return _fail_run(
                session,
                run,
                "time_series invariant violated: "
                "time_series_properties is empty after validation. "
                "The mapping_config may have bypassed "
                "validate_tabular_ontology_mapping -- re-approve "
                "the proposal to repair.",
                deferred_terminal_state=deferred_terminal_state,
            )
        return _dedupe_latest_per_identity(
            rows,
            identity_columns=validation.identity_columns,
            recency_column=None,
        )
    if validation.aggregation == "aggregate_per_identity":
        return aggregate_row_source(
            rows,
            identity_columns=validation.identity_columns,
            allow_blank_identity_values=validation.allow_blank_identity_values,
            preserve_first_columns={
                column
                for column in (
                    validation.name_column,
                    *validation.name_template_tokens,
                )
                if column
            },
        )
    return rows


def missing_relationship_targets_message(missing_targets: list[str]) -> str:
    missing_preview = "; ".join(missing_targets[:5])
    if len(missing_targets) > 5:
        missing_preview += f"; +{len(missing_targets) - 5} more"
    return (
        "relationship target mappings must materialize entities before "
        f"relationship projection runs: {missing_preview}"
    )


__all__ = ["missing_relationship_targets_message", "prepare_materialization_rows"]
