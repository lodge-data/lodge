"""Per-step metric logging for model runs, and the datasets a model reads and writes.

A metric is one value at one step of a run; logging the same name and step again
replaces the value, so a client can retry a batch safely. Datasets and outputs are
ordinary Lodge tables: this module only names them and reads which runs touched them.
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_owned_by, owned_by_clause
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelRun, ModelVersion
from backend.models.modeling.tracking import ModelDatasetLink, ModelRunMetric
from backend.models.tables.data_tables import DataTable
from backend.modules.modeling.compute_admission import ACTIVE_RUN_STATUSES
from backend.modules.modeling.contracts import ModelRunRead
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.tracking_contracts import (
    MAX_POINTS_PER_BATCH,
    MAX_POINTS_PER_RUN,
    DatasetUseRead,
    MetricPoint,
    MetricSeries,
    MetricSeriesPoint,
    ModelDatasetLinkRead,
    ModelDatasetRead,
    ModelDatasetsRead,
    ModelOutputRead,
    RunTrackingRead,
)

_HISTORY = TypeAdapter(list[MetricPoint])


def record_metric_points(session: Session, run: ModelRun, points: Sequence[MetricPoint]) -> int:
    """Store the points of one batch; a repeated name and step keeps the latest value.

    Raises a 422 when the run would hold more than ``MAX_POINTS_PER_RUN`` points. The
    transaction is left for the caller to commit or roll back.
    """

    for point in points:
        if not math.isfinite(point.value):
            raise ModelAdmissionError(
                "metric_not_finite",
                f"Metric {point.name!r} at step {point.step} is not a finite number; "
                "nothing in the batch was stored",
            )
    latest = {(point.name, point.step): point for point in points}
    now = utcnow()
    statement = pg_insert(ModelRunMetric).values(
        [
            {
                "id": uuid.uuid4(),
                "tenant_id": run.tenant_id,
                "project_branch_id": run.project_branch_id,
                "run_id": run.id,
                "name": point.name,
                "step": point.step,
                "value": point.value,
                "logged_at": now,
            }
            for point in latest.values()
        ]
    )
    session.execute(
        statement.on_conflict_do_update(
            constraint="uq_model_run_metrics_point",
            set_={"value": statement.excluded.value, "logged_at": statement.excluded.logged_at},
        )
    )
    stored = session.exec(
        select(func.count()).select_from(ModelRunMetric).where(ModelRunMetric.run_id == run.id)
    ).one()
    if stored > MAX_POINTS_PER_RUN:
        raise ModelAdmissionError(
            "metric_limit",
            f"A run keeps at most {MAX_POINTS_PER_RUN} metric points; log fewer steps "
            "or fewer metrics",
        )
    return len(latest)


def ingest_metric_history(session: Session, run: ModelRun, history: Any) -> str | None:
    """Store the per-step history a finished training run reported with its result.

    Returns why the history could not be stored, or None. A history problem never
    fails the run: the trained model is already verified, and the reason is kept on
    the run for the operator.
    """

    if history is None:
        return None
    try:
        points = _HISTORY.validate_python(history)
        with session.begin_nested():
            for start in range(0, len(points), MAX_POINTS_PER_BATCH):
                record_metric_points(session, run, points[start : start + MAX_POINTS_PER_BATCH])
    except ValidationError as exc:
        return f"The reported metric history is malformed: {exc.error_count()} invalid entries"
    except ModelAdmissionError as exc:
        return exc.message
    return None


def require_logging_run(run: ModelRun) -> None:
    if run.status not in ACTIVE_RUN_STATUSES:
        raise ModelAdmissionError(
            "run_finished",
            f"The run already ended as {run.status}; it no longer accepts metrics",
            status_code=409,
        )


def run_series(
    session: Session, run_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[MetricSeries]]:
    """Every logged series of each run, complete and ordered by step."""

    rows = session.exec(
        select(ModelRunMetric)
        .where(col(ModelRunMetric.run_id).in_(list(run_ids)))
        .order_by(col(ModelRunMetric.run_id), col(ModelRunMetric.name), col(ModelRunMetric.step))
    ).all()
    grouped: dict[uuid.UUID, dict[str, list[MetricSeriesPoint]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for row in rows:
        grouped[row.run_id][row.name].append(
            MetricSeriesPoint(step=row.step, value=row.value, logged_at=row.logged_at)
        )
    return {
        run_id: [MetricSeries(name=name, points=points) for name, points in by_name.items()]
        for run_id, by_name in grouped.items()
    }


def tracking_for_runs(session: Session, runs: Sequence[ModelRun]) -> list[RunTrackingRead]:
    from backend.modules.modeling.snapshot_access import require_run, require_version

    for run in runs:
        require_run(session, run)
    series = run_series(session, [run.id for run in runs])
    version_ids = [run.output_model_version_id for run in runs if run.output_model_version_id]
    versions = {
        version.id: version
        for version in session.exec(
            select(ModelVersion).where(col(ModelVersion.id).in_(version_ids))
        ).all()
    }
    for saved_version in versions.values():
        require_version(session, saved_version)
    result: list[RunTrackingRead] = []
    for run in runs:
        version = versions.get(run.output_model_version_id) if run.output_model_version_id else None
        parameters = run.run_spec.get("parameters")
        # Evaluation does not create a version. Its own result is the evidence;
        # version metrics are only a fallback for older training runs.
        summary_metrics = (run.result_summary or {}).get("metrics")
        if not isinstance(summary_metrics, dict):
            summary_metrics = dict(version.metrics_summary) if version is not None else {}
        result.append(
            RunTrackingRead(
                run=ModelRunRead.model_validate(run),
                parameters=parameters if isinstance(parameters, dict) else {},
                summary_metrics=summary_metrics,
                series=series.get(run.id, []),
            )
        )
    return result


def _table_binding_rows(runs: Sequence[ModelRun]) -> list[tuple[ModelRun, dict[str, Any]]]:
    return [
        (run, binding)
        for run in runs
        for binding in run.input_bindings
        if binding.get("kind", "datatable") == "datatable" and binding.get("table_id")
    ]


def model_datasets(
    session: Session,
    model: ModelAsset,
    *,
    can_read: Any,
) -> ModelDatasetsRead:
    """Every table the model declares or its runs read, and every table its runs wrote.

    ``can_read(table)`` is the caller's per-table audience check; a table it refuses is
    left out so listing never discloses a table the caller cannot open.
    """

    from backend.modules.modeling.snapshot_access import require_run

    runs = session.exec(
        select(ModelRun)
        .where(
            ModelRun.model_id == model.id,
            owned_by_clause(ModelRun, current_project_branch_id()),
        )
        .order_by(col(ModelRun.created_at).desc())
    ).all()
    for run in runs:
        require_run(session, run)
    links = session.exec(
        select(ModelDatasetLink)
        .where(
            ModelDatasetLink.model_id == model.id,
            ModelDatasetLink.project_branch_id == model.project_branch_id,
        )
        .order_by(col(ModelDatasetLink.created_at))
    ).all()
    bindings = _table_binding_rows(runs)
    table_ids = {link.datatable_id for link in links}
    table_ids.update(uuid.UUID(str(binding["table_id"])) for _, binding in bindings)
    table_ids.update(run.output_datatable_id for run in runs if run.output_datatable_id)
    tables = {
        table.id: table
        for table in session.exec(
            select(DataTable).where(col(DataTable.id).in_(list(table_ids)))
        ).all()
        if can_read(table)
    }

    declared: dict[uuid.UUID, list[ModelDatasetLinkRead]] = defaultdict(list)
    for link in links:
        declared[link.datatable_id].append(ModelDatasetLinkRead.model_validate(link))
    uses: dict[uuid.UUID, list[DatasetUseRead]] = defaultdict(list)
    for run, binding in bindings:
        table_id = uuid.UUID(str(binding["table_id"]))
        uses[table_id].append(
            DatasetUseRead(
                run_id=run.id,
                run_kind=run.run_kind,
                run_status=run.status,
                role=str(binding["role"]),
                transaction_id=uuid.UUID(str(binding["transaction_id"])),
                row_count=binding.get("row_count"),
                model_version_id=run.output_model_version_id or run.source_model_version_id,
                created_at=run.created_at,
            )
        )
    datasets = [
        ModelDatasetRead(
            table_id=table.id,
            display_name=table.display_name,
            row_count=table.row_count,
            declared=declared.get(table.id, []),
            uses=uses.get(table.id, []),
        )
        for table in tables.values()
        if table.id in declared or table.id in uses
    ]
    datasets.sort(key=lambda dataset: dataset.display_name.lower())
    outputs = [
        ModelOutputRead(
            table_id=tables[run.output_datatable_id].id,
            display_name=tables[run.output_datatable_id].display_name,
            row_count=tables[run.output_datatable_id].row_count,
            run_id=run.id,
            run_kind=run.run_kind,
            model_version_id=run.source_model_version_id or run.output_model_version_id,
            created_at=run.created_at,
        )
        for run in runs
        if run.output_datatable_id in tables
    ]
    return ModelDatasetsRead(datasets=datasets, outputs=outputs)


def link_dataset(
    session: Session,
    *,
    model: ModelAsset,
    table: DataTable,
    role: str,
    actor_id: uuid.UUID,
) -> ModelDatasetLink:
    """Declare ``table`` as the model's ``role`` dataset; declaring it twice returns the link."""

    if (
        table.project_id != model.project_id
        or not is_owned_by(table, model.project_branch_id, session)
        or table.archived_at is not None
    ):
        raise ModelAdmissionError("table_not_found", "Table not found", status_code=404)
    existing = session.exec(
        select(ModelDatasetLink).where(
            ModelDatasetLink.model_id == model.id,
            ModelDatasetLink.datatable_id == table.id,
            ModelDatasetLink.role == role,
        )
    ).one_or_none()
    if existing is not None:
        return existing
    link = ModelDatasetLink(
        tenant_id=model.tenant_id,
        project_branch_id=model.project_branch_id,
        model_id=model.id,
        project_id=model.project_id,
        datatable_id=table.id,
        role=role,
        created_by=actor_id,
    )
    session.add(link)
    session.flush()
    return link


__all__ = [
    "ingest_metric_history",
    "link_dataset",
    "model_datasets",
    "record_metric_points",
    "require_logging_run",
    "run_series",
    "tracking_for_runs",
]
