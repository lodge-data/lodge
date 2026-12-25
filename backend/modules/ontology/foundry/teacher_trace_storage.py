"""Durable object-storage artifacts for M1 teacher extraction traces."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.object_storage import ObjectStorageBackend, get_object_storage
from backend.modules.ontology.foundry.records_schema import DocumentExtraction

TEACHER_TRACE_ARTIFACT_SCHEMA = "lodge.ontology.teacher_trace.v1"


class TeacherTracePersistenceError(RuntimeError):
    """Raised when a paid teacher extraction cannot be retained durably."""


def persist_teacher_trace_artifact(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    projection_run_id: uuid.UUID,
    extraction: DocumentExtraction,
    object_storage: ObjectStorageBackend | None = None,
) -> dict[str, Any]:
    """Persist exact teacher calls plus the merged extraction, fail closed.

    The blob is immutable within one projection run and carries a content hash
    in its key. A retry opens a new projection run, so both paid teacher calls
    remain separately auditable even when they happen to produce equal output.
    """

    if not extraction.teacher_traces:
        raise TeacherTracePersistenceError(
            "teacher extraction returned no trace payload; refusing to commit ontology writes"
        )
    payload = {
        "schema": TEACHER_TRACE_ARTIFACT_SCHEMA,
        "tenant_id": str(tenant_id) if tenant_id is not None else None,
        "project_id": str(project_id),
        "document_id": str(document_id),
        "projection_run_id": str(projection_run_id),
        "extraction": extraction.model_dump(mode="json", exclude={"teacher_traces"}),
        "teacher_traces": extraction.teacher_traces,
    }
    blob = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(blob).hexdigest()
    tenant_key = str(tenant_id) if tenant_id is not None else "legacy"
    key = (
        f"ontology-extraction-traces/{tenant_key}/{project_id}/{document_id}/"
        f"{projection_run_id}/{digest}.json"
    )
    backend = object_storage or get_object_storage()
    try:
        with tenant_scope(tenant_id):
            stored = backend.put(key, blob, content_type="application/json")
    except Exception as exc:  # storage is a correctness boundary here
        raise TeacherTracePersistenceError(
            f"teacher trace object-storage write failed: {type(exc).__name__}"
        ) from exc
    if stored.size != len(blob):
        raise TeacherTracePersistenceError(
            f"teacher trace stored size mismatch: expected {len(blob)}, got {stored.size}"
        )
    return {
        "schema": TEACHER_TRACE_ARTIFACT_SCHEMA,
        "key": key,
        "sha256": digest,
        "size_bytes": len(blob),
        "trace_count": len(extraction.teacher_traces),
        "provider": str(extraction.extractor.get("provider", "")),
        "model": str(extraction.extractor.get("model", "")),
        "prompt_version": str(extraction.extractor.get("prompt_version", "")),
    }


__all__ = [
    "TEACHER_TRACE_ARTIFACT_SCHEMA",
    "TeacherTracePersistenceError",
    "persist_teacher_trace_artifact",
]
