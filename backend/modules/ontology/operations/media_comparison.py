"""Cancellable before/after image comparison for governed operations."""

from __future__ import annotations

import logging
import uuid
from io import BytesIO
from typing import Any

from PIL import Image, ImageChops
from sqlmodel import Session

from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.progress import record_operation_progress

logger = logging.getLogger(__name__)
OPERATION_MEDIA_PROGRESS_KIND = "ontology_operation_media_comparison"
_MAX_PIXELS = 40_000_000


def enqueue_media_comparison(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    before_id, after_id = _configured_file_ids(operation_type, run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_MEDIA_PROGRESS_KIND,
        stage="queued",
        detail="Waiting to compare the two captures",
    )
    session.flush()
    return {
        "adapter": "media_comparison",
        "before_file_id": str(before_id),
        "after_file_id": str(after_id),
        "target_entity_id": str(target.id),
        "handed_off": True,
    }


def execute_media_comparison(session: Session, *, run_id: uuid.UUID) -> None:
    from backend.modules.ontology.operations.run_scope import load_operation_run

    run = load_operation_run(session, run_id)
    if run is None:
        logger.warning("Media comparison run %s is gone", run_id)
        return
    if run.status != "executing":
        return
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    if operation_type is None:
        _finish_failed(session, run, "operation type is unavailable")
        return
    try:
        before_id, after_id = _configured_file_ids(operation_type, run)
        before = _load_file(session, run, before_id)
        after = _load_file(session, run, after_id)
        if _cancelled(session, run):
            _finish_cancelled(session, run)
            return
        _progress(session, run, "reading", "Reading source captures")
        storage = get_object_storage()
        before_bytes = storage.get(before.blob_key)
        after_bytes = storage.get(after.blob_key)
        if _cancelled(session, run):
            _finish_cancelled(session, run)
            return
        _progress(session, run, "comparing", "Comparing aligned pixels")
        comparison = compare_images(before_bytes, after_bytes)
        run.result = {
            **dict(run.result or {}),
            "media_comparison": {
                **comparison,
                "before_file_id": str(before.id),
                "after_file_id": str(after.id),
                "method": "absolute_pixel_difference",
                "source_class": "deterministic",
            },
        }
        run.source_refs = _source_refs(run, before, after)
        session.add(run)
    except Exception as exc:  # noqa: BLE001 - persisted for the authorized operator
        logger.exception("Media comparison failed for run %s", run_id)
        _finish_failed(session, run, str(exc))
        return
    if _cancelled(session, run):
        _finish_cancelled(session, run)
        return
    _finish_succeeded(session, run)


def compare_images(before_bytes: bytes, after_bytes: bytes) -> dict[str, Any]:
    """Compare two raster captures and return an explicit evidence region."""
    before = _decode(before_bytes)
    after = _decode(after_bytes)
    width = min(before.width, after.width)
    height = min(before.height, after.height)
    if (before.width, before.height) != (width, height):
        before = before.resize((width, height))
    if (after.width, after.height) != (width, height):
        after = after.resize((width, height))
    difference = ImageChops.difference(before, after).convert("L")
    changed = difference.point(lambda value: 255 if value >= 18 else 0)
    histogram = changed.histogram()
    changed_pixels = sum(histogram[1:])
    total_pixels = max(1, width * height)
    ratio = changed_pixels / total_pixels
    bbox = changed.getbbox()
    regions: list[dict[str, Any]] = []
    if bbox is not None:
        left, top, right, bottom = bbox
        regions.append(
            {
                "bbox_normalized": [
                    round(left / width, 6),
                    round(top / height, 6),
                    round(right / width, 6),
                    round(bottom / height, 6),
                ],
                "changed_pixel_ratio": round(ratio, 6),
            }
        )
    return {
        "change_detected": bbox is not None,
        "changed_pixel_ratio": round(ratio, 6),
        "confidence": 1.0,
        "evidence_regions": regions,
        "image_size": {"width": width, "height": height},
    }


def _decode(data: bytes) -> Image.Image:
    image = Image.open(BytesIO(data))
    if image.width * image.height > _MAX_PIXELS:
        raise OperationValidationError("image exceeds the 40 megapixel comparison limit")
    image.load()
    return image.convert("RGB")


def _configured_file_ids(
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
) -> tuple[uuid.UUID, uuid.UUID]:
    config = operation_type.adapter_config or {}
    values = run.parameters or {}
    try:
        return (
            uuid.UUID(str(values.get("before_file_id") or config["before_file_id"])),
            uuid.UUID(str(values.get("after_file_id") or config["after_file_id"])),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise OperationValidationError("media comparison file ids are invalid") from exc


def _load_file(session: Session, run: OntologyOperationRun, file_id: uuid.UUID) -> FileAsset:
    row = session.get(FileAsset, file_id)
    if (
        row is None
        or row.deleted_at is not None
        or row.project_id != run.project_id
        or row.tenant_id != run.tenant_id
        or not row.content_type.startswith("image/")
        or not row.blob_key
    ):
        raise OperationValidationError("comparison source is not an accessible project image")
    return row


def _source_refs(
    run: OntologyOperationRun, before: FileAsset, after: FileAsset
) -> list[dict[str, Any]]:
    refs = list(run.source_refs or [])
    known = {(str(ref.get("kind")), str(ref.get("id"))) for ref in refs}
    for role, file in (("before", before), ("after", after)):
        if ("file", str(file.id)) not in known:
            refs.append({"kind": "file", "id": str(file.id), "role": role})
    return refs


def _cancelled(session: Session, run: OntologyOperationRun) -> bool:
    session.refresh(run, attribute_names=["cancel_requested_at", "status"])
    return run.cancel_requested_at is not None or run.status == "cancelled"


def _progress(session: Session, run: OntologyOperationRun, stage: str, detail: str) -> None:
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_MEDIA_PROGRESS_KIND,
        stage=stage,
        detail=detail,
    )
    # Commit phase progress so polling operators can see it while pixel work is
    # still running. No domain mutation occurs before the terminal transaction.
    session.commit()
    session.refresh(run)


def _finish_succeeded(session: Session, run: OntologyOperationRun) -> None:
    from backend.models.base import utcnow
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    run.status = "succeeded"
    run.executed_at = utcnow()
    run.error = None
    session.add(run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_MEDIA_PROGRESS_KIND,
        stage="succeeded",
        detail="Comparison complete",
        status="completed",
    )
    _record_event(session, run, "succeeded", actor_id=run.executed_by, payload=run.result)
    _emit_outcome(session, run, "succeeded", actor_id=run.executed_by)


def _finish_failed(session: Session, run: OntologyOperationRun, error: str) -> None:
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    run.status = "failed"
    run.error = error
    session.add(run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_MEDIA_PROGRESS_KIND,
        stage="failed",
        detail=error,
        status="failed",
    )
    _record_event(session, run, "failed", actor_id=run.executed_by, payload={"error": error})
    _emit_outcome(
        session,
        run,
        "failed",
        actor_id=run.executed_by,
        error_kind="MediaComparisonError",
    )


def _finish_cancelled(session: Session, run: OntologyOperationRun) -> None:
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    run.status = "cancelled"
    run.error = None
    session.add(run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=OPERATION_MEDIA_PROGRESS_KIND,
        stage="cancelled",
        detail="Cancelled by operator",
        status="cancelled",
    )
    _record_event(session, run, "cancelled", actor_id=run.executed_by)
    _emit_outcome(session, run, "cancelled", actor_id=run.executed_by)


__all__ = [
    "OPERATION_MEDIA_PROGRESS_KIND",
    "compare_images",
    "enqueue_media_comparison",
    "execute_media_comparison",
]
