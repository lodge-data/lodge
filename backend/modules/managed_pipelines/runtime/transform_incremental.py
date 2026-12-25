"""Incremental transform runs for live pipelines.

On a live (stream-triggered) run a transform reads only the rows its primary
input gained since it last ran and appends its result to its output table, so
each window costs what arrived in that window rather than the whole stream so
far. The primary input is the transform's first DataTable input; any further
inputs are reference tables and are read in full, so a lookup join still sees
every reference row.

That is only right for a primary input that is append-only: a live source's
stream table, or the output of a transform that itself ran incrementally. A
stream run over any other table (a market feed upserting prices, say) keeps
reprocessing the whole table. A node can force either mode with ``incremental``.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any

import pandas as pd
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.transforms.incremental import IncrementalInputs
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.read_cursors import CONSUMER_INCREMENTAL_TRANSFORM
from backend.models.transforms import Transform, TransformKind
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.nodes.connectors import is_live_connector_type
from backend.modules.managed_pipelines.runs.streaming import is_stream_run
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.table_cursors import NewRows, advance, new_rows

#: How many transforms deep an append-only input is traced back to its source.
_MAX_DERIVATION_DEPTH = 8


@dataclass(frozen=True)
class IncrementalPlan:
    primary: DataTable
    pending: NewRows
    inputs: IncrementalInputs

    @property
    def new_row_count(self) -> int:
        return len(self.pending.rows)


def incremental_requested(
    session: Session,
    *,
    config: dict[str, Any],
    run: ManagedPipelineRun | None,
    project: Project,
    inputs: list[dict[str, Any]],
) -> bool:
    configured = config.get("incremental")
    if isinstance(configured, bool):
        return configured
    if run is None or not is_stream_run(run):
        return False
    primary = _first_table(session, project, inputs)
    return primary is not None and _append_only(session, project, primary, depth=0)


def _append_only(session: Session, project: Project, table: DataTable, *, depth: int) -> bool:
    """Whether rows only ever arrive in ``table``: a live source's stream table, or
    a SQL transform's output whose own primary input is append-only."""

    if table.connector_config_id is not None:
        connector = visible_scoped_row_or_none(session, ConnectorConfig, table.connector_config_id)
        return connector is not None and is_live_connector_type(connector.connector_type)
    if depth >= _MAX_DERIVATION_DEPTH:
        return False
    producer = session.exec(
        select(Transform)
        .where(col(Transform.project_id) == project.id)
        .where(col(Transform.output_asset_id) == table.id)
    ).first()
    if producer is None or producer.kind != TransformKind.SQL.value:
        return False
    upstream = _first_table(session, project, list(producer.inputs or []))
    return upstream is not None and _append_only(session, project, upstream, depth=depth + 1)


def plan_incremental(
    session: Session, *, project: Project, transform: Transform, inputs: list[dict[str, Any]]
) -> IncrementalPlan:
    if transform.kind != TransformKind.SQL.value:
        raise ManagedPipelineValidationError(
            "Only SQL transforms run incrementally on a live pipeline. Rewrite this step "
            "as SQL, or set incremental to false to reprocess the whole table every window."
        )
    primary = _primary_table(session, project, inputs)
    pending = new_rows(
        session,
        datatable=primary,
        consumer_kind=CONSUMER_INCREMENTAL_TRANSFORM,
        consumer_id=transform.id,
    )
    window = f"{pending.after_transaction_id}:{pending.head_transaction_id}"
    key = hashlib.sha256(f"{transform.id}:{transform.version}:{window}".encode()).hexdigest()
    frame = pd.DataFrame(pending.rows) if pending.rows else _empty_frame(primary)
    return IncrementalPlan(
        primary=primary,
        pending=pending,
        inputs=IncrementalInputs(rows={primary.id: frame}, idempotency_key=f"incr:{key}"),
    )


def commit_incremental(session: Session, *, transform: Transform, plan: IncrementalPlan) -> None:
    """Record that the transform has processed its primary input through this window."""

    advance(
        session,
        datatable=plan.primary,
        consumer_kind=CONSUMER_INCREMENTAL_TRANSFORM,
        consumer_id=transform.id,
        transaction_id=plan.pending.head_transaction_id,
    )


def _primary_table(session: Session, project: Project, inputs: list[dict[str, Any]]) -> DataTable:
    table = _first_table(session, project, inputs)
    if table is None:
        raise ManagedPipelineValidationError(
            "An incremental transform needs a DataTable input to read new rows from."
        )
    return table


def _first_table(
    session: Session, project: Project, inputs: list[dict[str, Any]]
) -> DataTable | None:
    for entry in inputs:
        if not isinstance(entry, dict) or entry.get("kind") != AssetKind.DATATABLE.value:
            continue
        try:
            table_id = uuid.UUID(str(entry.get("id")))
        except ValueError:
            continue
        table = session.get(DataTable, table_id)
        if table is not None and table.project_id == project.id and table.archived_at is None:
            return table
    return None


def _empty_frame(table: DataTable) -> pd.DataFrame:
    return pd.DataFrame(
        columns=[str(column.get("name")) for column in table.columns or [] if column.get("name")]
    )


__all__ = [
    "IncrementalPlan",
    "commit_incremental",
    "incremental_requested",
    "plan_incremental",
]
