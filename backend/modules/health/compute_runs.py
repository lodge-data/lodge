"""Durable health-compute run orchestration."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Callable

from sqlmodel import Session, col, select

from backend.core.ops.tasks.system.health import _assets_missing_lineage_status
from backend.models.base import utcnow
from backend.models.operations.health_compute_runs import (
    SOURCE_MANUAL,
    STATUS_CANCELLED,
    STATUS_FAILURE,
    STATUS_PLANNING,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    HealthComputeBatch,
    HealthComputeRun,
)
from backend.modules.assets.descriptor import AssetDescriptor
from backend.modules.health.compute import compute_asset_health

BATCH_SIZE = 5000


def create_health_compute_run(
    session: Session,
    *,
    requested_by: uuid.UUID | None,
    source: str = SOURCE_MANUAL,
) -> HealthComputeRun:
    run = HealthComputeRun(
        source=source,
        requested_by=requested_by,
        status=STATUS_QUEUED,
        progress_message="Waiting for a worker to plan health compute batches.",
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def latest_health_compute_run(session: Session) -> HealthComputeRun | None:
    return session.exec(
        select(HealthComputeRun).order_by(col(HealthComputeRun.created_at).desc()).limit(1)
    ).first()


def cancel_health_compute_run(session: Session, run_id: uuid.UUID) -> HealthComputeRun:
    run = _lock_run(session, run_id)
    if run is None:
        raise ValueError(f"Health compute run not found: {run_id}")
    if run.status in {STATUS_SUCCESS, STATUS_FAILURE, STATUS_CANCELLED}:
        return run

    now = utcnow()
    run.status = STATUS_CANCELLED
    run.finished_at = now
    run.progress_message = "Health compute run was cancelled."
    queued_batches = session.exec(
        select(HealthComputeBatch)
        .where(HealthComputeBatch.run_id == run_id)
        .where(HealthComputeBatch.status == STATUS_QUEUED)
        .with_for_update()
    ).all()
    cancelled_count = 0
    for batch in queued_batches:
        batch.status = STATUS_CANCELLED
        batch.finished_at = now
        session.add(batch)
        cancelled_count += 1
    run.queued_batches = max(0, run.queued_batches - cancelled_count)
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def plan_health_compute_run(
    session: Session,
    run_id: uuid.UUID,
    *,
    enqueue_batch: Callable[[uuid.UUID], None],
) -> None:
    run = _lock_run(session, run_id)
    if run is None or run.status not in {STATUS_QUEUED, STATUS_PLANNING}:
        return

    now = utcnow()
    run.status = STATUS_PLANNING
    run.started_at = run.started_at or now
    run.progress_message = "Planning health compute batches."
    session.add(run)
    session.commit()

    batch_ids: list[uuid.UUID] = []
    batch_index = 0
    total_assets = 0
    offset = 0
    while True:
        assets = _assets_missing_lineage_status(session, limit=BATCH_SIZE, offset=offset)
        if not assets:
            break
        refs = [_serialize_descriptor(descriptor) for descriptor, _project_name in assets]
        batch = HealthComputeBatch(
            run_id=run_id,
            batch_index=batch_index,
            status=STATUS_QUEUED,
            asset_refs=refs,
            total_assets=len(refs),
        )
        session.add(batch)
        session.flush()
        batch_ids.append(batch.id)
        batch_index += 1
        total_assets += len(refs)
        offset += len(assets)
        if len(assets) < BATCH_SIZE:
            break

    run = _lock_run(session, run_id)
    if run is None or run.status == STATUS_CANCELLED:
        session.rollback()
        return
    run.total_batches = batch_index
    run.queued_batches = batch_index
    run.running_batches = 0
    run.succeeded_batches = 0
    run.failed_batches = 0
    run.total_assets = total_assets
    run.processed_assets = 0
    run.failed_assets = 0
    if total_assets == 0:
        run.status = STATUS_SUCCESS
        run.finished_at = utcnow()
        run.progress_message = "Health compute is already current."
    else:
        run.status = STATUS_RUNNING
        run.progress_message = f"Queued {batch_index} batches for {total_assets} assets."
    session.add(run)
    session.commit()

    for batch_id in batch_ids:
        enqueue_batch(batch_id)


def process_health_compute_batch(session: Session, batch_id: uuid.UUID) -> None:
    batch = _lock_batch(session, batch_id)
    if batch is None or batch.status != STATUS_QUEUED:
        return
    run = _lock_run(session, batch.run_id)
    if run is None or run.status == STATUS_CANCELLED:
        batch.status = STATUS_CANCELLED
        batch.finished_at = utcnow()
        session.add(batch)
        session.commit()
        return

    now = utcnow()
    batch.status = STATUS_RUNNING
    batch.started_at = now
    batch.error_text = None
    run.status = STATUS_RUNNING
    run.queued_batches = max(0, run.queued_batches - 1)
    run.running_batches += 1
    run.progress_message = "Health compute workers are processing asset batches."
    session.add(batch)
    session.add(run)
    session.commit()

    failed = 0
    attempted = 0
    try:
        for ref in batch.asset_refs:
            if attempted % 100 == 0 and _run_was_cancelled(session, batch.run_id):
                batch = _lock_batch(session, batch_id)
                run = _lock_run(session, batch.run_id) if batch is not None else None
                if batch is not None:
                    batch.status = STATUS_CANCELLED
                    batch.finished_at = utcnow()
                    batch.processed_assets = attempted
                    batch.failed_assets = failed
                    session.add(batch)
                if run is not None:
                    run.running_batches = max(0, run.running_batches - 1)
                    run.processed_assets += attempted
                    run.failed_assets += failed
                    session.add(run)
                if batch is not None or run is not None:
                    session.commit()
                return
            descriptor = _deserialize_descriptor(ref)
            attempted += 1
            written = compute_asset_health(
                session,
                descriptor,
                tenant_id=descriptor.tenant_id,
            )
            if written == 0:
                failed += 1
        session.commit()
    except Exception as exc:
        session.rollback()
        _finish_batch(session, batch_id, attempted=attempted, failed=max(1, failed), error=exc)
        return

    _finish_batch(session, batch_id, attempted=attempted, failed=failed, error=None)


def _finish_batch(
    session: Session,
    batch_id: uuid.UUID,
    *,
    attempted: int,
    failed: int,
    error: Exception | None,
) -> None:
    batch = _lock_batch(session, batch_id)
    if batch is None:
        return
    run = _lock_run(session, batch.run_id)
    if run is None:
        return

    batch.processed_assets = attempted
    batch.failed_assets = failed
    batch.finished_at = utcnow()
    if error is not None or failed > 0:
        batch.status = STATUS_FAILURE
        batch.error_text = str(error)[:2000] if error else f"{failed} assets failed"
        run.failed_batches += 1
    else:
        batch.status = STATUS_SUCCESS
        run.succeeded_batches += 1

    run.running_batches = max(0, run.running_batches - 1)
    run.processed_assets += attempted
    run.failed_assets += failed
    if run.queued_batches == 0 and run.running_batches == 0:
        run.finished_at = utcnow()
        run.status = STATUS_FAILURE if run.failed_batches > 0 else STATUS_SUCCESS
        run.progress_message = (
            f"Finished {run.processed_assets} assets with {run.failed_assets} failures."
        )
    else:
        run.progress_message = (
            f"Processed {run.processed_assets} of {run.total_assets} assets."
        )

    session.add(batch)
    session.add(run)
    session.commit()


def _lock_run(session: Session, run_id: uuid.UUID) -> HealthComputeRun | None:
    stmt = (
        select(HealthComputeRun)
        .where(HealthComputeRun.id == run_id)
        .with_for_update()
    )
    return session.exec(stmt).first()


def _lock_batch(session: Session, batch_id: uuid.UUID) -> HealthComputeBatch | None:
    stmt = (
        select(HealthComputeBatch)
        .where(HealthComputeBatch.id == batch_id)
        .with_for_update()
    )
    return session.exec(stmt).first()


def _run_was_cancelled(session: Session, run_id: uuid.UUID) -> bool:
    session.expire_all()
    status_value = session.exec(
        select(HealthComputeRun.status).where(HealthComputeRun.id == run_id)
    ).first()
    return status_value == STATUS_CANCELLED


def _serialize_descriptor(descriptor: AssetDescriptor) -> dict[str, Any]:
    return {
        "id": str(descriptor.id),
        "kind": descriptor.kind.value,
        "name": descriptor.name,
        "project_id": str(descriptor.project_id) if descriptor.project_id else None,
        "tenant_id": str(descriptor.tenant_id) if descriptor.tenant_id else None,
        "created_at": descriptor.created_at.isoformat(),
        "updated_at": descriptor.updated_at.isoformat(),
        "archived_at": descriptor.archived_at.isoformat() if descriptor.archived_at else None,
        "last_materialized_at": (
            descriptor.last_materialized_at.isoformat()
            if descriptor.last_materialized_at
            else None
        ),
        "staleness": descriptor.staleness,
        "quality_status": descriptor.quality_status,
        "size_metric": descriptor.size_metric,
        "owner_id": str(descriptor.owner_id) if descriptor.owner_id else None,
        "source_ref": str(descriptor.source_ref) if descriptor.source_ref else None,
        "tags": [tag.model_dump(mode="json") for tag in descriptor.tags],
        "thumbnail": (
            descriptor.thumbnail.model_dump(mode="json") if descriptor.thumbnail else None
        ),
    }


def _deserialize_descriptor(ref: dict[str, Any]) -> AssetDescriptor:
    data = dict(ref)
    for key in (
        "id",
        "project_id",
        "tenant_id",
        "owner_id",
        "source_ref",
    ):
        if data.get(key):
            data[key] = uuid.UUID(data[key])
    for key in (
        "created_at",
        "updated_at",
        "archived_at",
        "last_materialized_at",
    ):
        if data.get(key):
            data[key] = datetime.fromisoformat(data[key])
    return AssetDescriptor.model_validate(data)
