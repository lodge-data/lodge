"""Verified external-task outputs materialized as governed Lodge files."""

from __future__ import annotations

import hashlib
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlmodel import Session

from backend.core.files import create_verified_stream_file_asset
from backend.core.policies.project_policy import (
    ProjectPolicyError,
    ProjectPolicyOperation,
    enforce_project_policy,
)
from backend.models.file_asset import FileAsset
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.cleanup import delete_written_keys
from backend.modules.object_storage.transaction_writes import track_transaction_writes
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_artifacts import (
    valid_artifact_content_type,
)
from backend.modules.ontology.operations.external_task_protocol import ExternalTaskClient

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_OUTPUT_ARTIFACTS = 16


def parse_output_artifacts(
    result: dict[str, Any], *, max_output_bytes: int
) -> list[dict[str, Any]]:
    raw = result.get("output_artifacts", [])
    if not isinstance(raw, list) or len(raw) > MAX_OUTPUT_ARTIFACTS:
        raise OperationValidationError("external task output_artifacts must be a bounded array")
    parsed: list[dict[str, Any]] = []
    names: set[str] = set()
    total = 0
    for index, item in enumerate(raw):
        if not isinstance(item, dict) or set(item) != {
            "name",
            "path",
            "filename",
            "content_type",
            "size_bytes",
            "sha256",
        }:
            raise OperationValidationError(
                f"external task output_artifacts[{index}] has an invalid shape"
            )
        name = item["name"]
        filename = item["filename"]
        size = item["size_bytes"]
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name in names:
            raise OperationValidationError("external task output artifact names are invalid")
        if item["path"] != f"outputs/{name}":
            raise OperationValidationError("external task output artifact path is invalid")
        if (
            not isinstance(filename, str)
            or not filename
            or len(filename) > 512
            or Path(filename).name != filename
        ):
            raise OperationValidationError("external task output artifact filename is invalid")
        if not valid_artifact_content_type(item["content_type"]):
            raise OperationValidationError("external task output artifact content type is invalid")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise OperationValidationError("external task output artifact size is invalid")
        if not isinstance(item["sha256"], str) or not _SHA256.fullmatch(item["sha256"]):
            raise OperationValidationError("external task output artifact SHA-256 is invalid")
        total += size
        if total > max_output_bytes:
            raise OperationValidationError("external task outputs exceed the endpoint limit")
        names.add(name)
        parsed.append(dict(item))
    return parsed


def materialize_output_artifacts(
    session: Session,
    *,
    client: ExternalTaskClient,
    task_id: str,
    run: OntologyOperationRun,
    declarations: list[dict[str, Any]],
    cancel_check: Callable[[], None],
) -> list[FileAsset]:
    files: list[FileAsset] = []
    actor_id = run.approved_by or run.executed_by or run.proposed_by
    try:
        enforce_project_policy(
            session,
            project_id=run.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            actor_id=actor_id,
        )
    except ProjectPolicyError as exc:
        raise OperationValidationError("project policy blocked external task outputs") from exc
    try:
        for declaration in declarations:
            with tempfile.TemporaryFile(mode="w+b") as staged:
                client.download_output(
                    task_id=task_id,
                    artifact=declaration,
                    destination=staged,
                    cancel_check=cancel_check,
                )
                staged.seek(0)
                digest = hashlib.sha256()
                for chunk in iter(lambda: staged.read(1024 * 1024), b""):
                    cancel_check()
                    digest.update(chunk)
                if digest.hexdigest() != declaration["sha256"]:
                    raise OperationValidationError("external task output bytes failed SHA-256")
                staged.seek(0)
                files.append(
                    create_verified_stream_file_asset(
                        session,
                        project_id=run.project_id,
                        tenant_id=run.tenant_id,
                        created_by=actor_id,
                        source=staged,
                        size_bytes=declaration["size_bytes"],
                        content_hash=declaration["sha256"],
                        filename=declaration["filename"],
                        content_type=declaration["content_type"],
                        metadata={
                            "source_operation_run_id": str(run.id),
                            "external_task_id": task_id,
                            "external_artifact_name": declaration["name"],
                        },
                    )
                )
    except Exception:
        delete_written_keys(get_object_storage(), [file.blob_key for file in files])
        if session.is_active:
            for file in files:
                session.delete(file)
            session.flush()
        raise
    track_transaction_writes(session, (file.blob_key for file in files))
    return files


def output_file_payload(file: FileAsset, *, name: str) -> dict[str, Any]:
    return {
        "name": name,
        "file_id": str(file.id),
        "filename": file.filename,
        "content_type": file.content_type,
        "size_bytes": file.size_bytes,
        "sha256": file.content_hash,
    }


__all__ = ["materialize_output_artifacts", "output_file_payload", "parse_output_artifacts"]
