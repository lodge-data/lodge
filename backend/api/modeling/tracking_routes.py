"""Run metric logging, run comparison, and the datasets a model reads and writes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.modeling.errors import ModelingRoute
from backend.api.modeling.routes import _model_or_404, _raise_admission
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.modeling.lifecycle import ModelAsset, ModelRun
from backend.models.modeling.tracking import ModelDatasetLink
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.events import build_domain_event, publish_and_persist
from backend.modules.modeling.errors import ModelAdmissionError
from backend.modules.modeling.tracking import (
    link_dataset,
    model_datasets,
    record_metric_points,
    require_logging_run,
    tracking_for_runs,
)
from backend.modules.modeling.tracking_contracts import (
    MAX_COMPARED_RUNS,
    MetricBatch,
    MetricBatchRead,
    ModelDatasetLinkCreate,
    ModelDatasetLinkRead,
    ModelDatasetsRead,
    ModelRunTrackingRead,
)

router = APIRouter(tags=["models"], route_class=ModelingRoute)


def _table_reader(session: Session, model: ModelAsset, user: AuthUser):
    def can_read(table: DataTable) -> bool:
        try:
            verify_asset_capability(
                session,
                project_id=model.project_id,
                asset_kind=AssetKind.DATATABLE,
                asset_id=table.id,
                user=user,
                required_capability="asset.read.content",
                detail="Table not found",
            )
        except HTTPException:
            return False
        return True

    return can_read


@router.post("/model-runs/{run_id}/metrics", response_model=MetricBatchRead)
def log_run_metrics(
    run_id: uuid.UUID,
    body: MetricBatch,
    user: AuthUser = Depends(get_current_user),
) -> MetricBatchRead:
    """Log per-step metric values for a run that has not ended."""

    with get_session() as session:
        run = visible_scoped_row_or_none(session, ModelRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Model run not found")
        _model_or_404(session, run.model_id, user, "model.train")
        try:
            require_logging_run(run)
            accepted = record_metric_points(session, run, body.points)
            session.commit()
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
        return MetricBatchRead(accepted=accepted)


@router.get("/models/{model_id}/run-tracking", response_model=ModelRunTrackingRead)
def get_run_tracking(
    model_id: uuid.UUID,
    run_ids: list[uuid.UUID] = Query(min_length=1, max_length=MAX_COMPARED_RUNS),
    user: AuthUser = Depends(get_current_user),
) -> ModelRunTrackingRead:
    """The chosen runs with their full metric series, in the order requested."""

    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.read")
        rows = session.exec(
            select(ModelRun).where(
                col(ModelRun.id).in_(run_ids),
                ModelRun.model_id == model.id,
                owned_by_clause(ModelRun, current_project_branch_id()),
            )
        ).all()
        by_id = {run.id: run for run in rows}
        missing = [run_id for run_id in run_ids if run_id not in by_id]
        if missing:
            raise HTTPException(status_code=404, detail="Model run not found")
        return ModelRunTrackingRead(
            runs=tracking_for_runs(session, [by_id[run_id] for run_id in dict.fromkeys(run_ids)])
        )


@router.get("/models/{model_id}/datasets", response_model=ModelDatasetsRead)
def list_model_datasets(
    model_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> ModelDatasetsRead:
    """Every table the model declares or its runs read, and every table its runs wrote."""

    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.read")
        return model_datasets(session, model, can_read=_table_reader(session, model, user))


@router.post(
    "/models/{model_id}/datasets",
    response_model=ModelDatasetLinkRead,
    status_code=status.HTTP_201_CREATED,
)
def declare_model_dataset(
    model_id: uuid.UUID,
    body: ModelDatasetLinkCreate,
    user: AuthUser = Depends(get_current_user),
) -> ModelDatasetLinkRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.write")
        verify_project_irb_active(
            session, model.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session,
            model.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        table = visible_scoped_row_or_none(session, DataTable, body.table_id)
        if table is None or not _table_reader(session, model, user)(table):
            raise HTTPException(status_code=404, detail="Table not found")
        try:
            link = link_dataset(
                session, model=model, table=table, role=body.role, actor_id=actor_id
            )
        except ModelAdmissionError as exc:
            session.rollback()
            _raise_admission(exc)
        publish_and_persist(
            session,
            build_domain_event(
                "model.dataset.linked",
                actor_id=actor_id,
                asset_kind="model",
                asset_id=model.id,
                project_id=model.project_id,
                tenant_id=model.tenant_id,
                payload={"table_id": str(table.id), "role": body.role},
            ),
        )
        session.commit()
        session.refresh(link)
        return ModelDatasetLinkRead.model_validate(link)


@router.delete("/models/{model_id}/datasets/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_model_dataset(
    model_id: uuid.UUID,
    link_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    actor_id = parse_actor(user)
    with get_session() as session:
        model = _model_or_404(session, model_id, user, "model.write")
        link = session.get(ModelDatasetLink, link_id)
        if link is None or link.model_id != model.id:
            raise HTTPException(status_code=404, detail="Dataset link not found")
        table_id, role = link.datatable_id, link.role
        session.delete(link)
        publish_and_persist(
            session,
            build_domain_event(
                "model.dataset.unlinked",
                actor_id=actor_id,
                asset_kind="model",
                asset_id=model.id,
                project_id=model.project_id,
                tenant_id=model.tenant_id,
                payload={"table_id": str(table_id), "role": role},
            ),
        )
        session.commit()


__all__ = ["router"]
