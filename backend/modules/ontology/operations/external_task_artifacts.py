"""Governed file inputs for deployment-owned external task adapters."""

from __future__ import annotations

import hashlib
import re
import tempfile
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, BinaryIO

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.policies.project_policy import (
    ProjectPolicyError,
    ProjectPolicyOperation,
    enforce_project_policy,
)
from backend.models.file_asset import FileAsset
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.object_storage import ObjectStorageBackend, get_object_storage
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_protocol import ExternalTaskClient
from backend.modules.ontology.operations.external_task_world_inputs import (
    RESERVED_WORLD_INPUT_NAMES,
)

MAX_INPUT_ARTIFACTS = 16
_ARTIFACT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_PARAMETER_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9._-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def valid_artifact_content_type(value: object) -> bool:
    if not isinstance(value, str) or not value or len(value) > 256 or not value.isascii():
        return False
    media_type = value.partition(";")[0].strip()
    return (
        media_type.count("/") == 1
        and all(part.strip() for part in media_type.split("/"))
        and not any(ord(character) < 32 or ord(character) == 127 for character in value)
    )


@dataclass(frozen=True)
class ExternalTaskInputArtifact:
    name: str
    file: FileAsset

    def payload(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": f"inputs/{self.name}",
            "file_id": str(self.file.id),
            "filename": self.file.filename,
            "content_type": self.file.content_type or "application/octet-stream",
            "size_bytes": self.file.size_bytes,
            "sha256": self.file.content_hash,
        }


def parse_input_artifact_bindings(config: dict[str, Any]) -> list[dict[str, Any]]:
    raw_bindings = config.get("input_artifacts", [])
    if not isinstance(raw_bindings, list):
        raise OperationValidationError("external_task input_artifacts must be an array")
    if len(raw_bindings) > MAX_INPUT_ARTIFACTS:
        raise OperationValidationError(
            f"external_task supports at most {MAX_INPUT_ARTIFACTS} input artifacts"
        )
    parsed: list[dict[str, Any]] = []
    names: set[str] = set()
    parameters: set[str] = set()
    for index, binding in enumerate(raw_bindings):
        if not isinstance(binding, dict):
            raise OperationValidationError(
                f"external_task input_artifacts[{index}] must be an object"
            )
        name = binding.get("name")
        parameter = binding.get("parameter")
        content_types = binding.get("content_types", [])
        if not isinstance(name, str) or not _ARTIFACT_NAME.fullmatch(name):
            raise OperationValidationError(
                f"external_task input_artifacts[{index}] has an invalid name"
            )
        if name in RESERVED_WORLD_INPUT_NAMES:
            raise OperationValidationError(
                f"external_task input artifact name {name!r} is reserved"
            )
        if not isinstance(parameter, str) or not _PARAMETER_NAME.fullmatch(parameter):
            raise OperationValidationError(
                f"external_task input_artifacts[{index}] has an invalid parameter"
            )
        if name in names or parameter in parameters:
            raise OperationValidationError(
                "external_task input artifact names and parameters must be unique"
            )
        if not isinstance(content_types, list) or any(
            not valid_artifact_content_type(value) for value in content_types
        ):
            raise OperationValidationError(
                f"external_task input_artifacts[{index}].content_types must be strings"
            )
        names.add(name)
        parameters.add(parameter)
        parsed.append(
            {
                "name": name,
                "parameter": parameter,
                "content_types": tuple(content_types),
            }
        )
    return parsed


def resolve_input_artifacts(
    session: Session,
    *,
    run: OntologyOperationRun,
    config: dict[str, Any],
    max_input_bytes: int,
) -> list[ExternalTaskInputArtifact]:
    bindings = parse_input_artifact_bindings(config)
    if not bindings:
        return []
    parameters = dict(run.parameters or {})
    requested: dict[uuid.UUID, dict[str, Any]] = {}
    for binding in bindings:
        raw_file_id = parameters.get(binding["parameter"])
        try:
            file_id = uuid.UUID(str(raw_file_id))
        except (TypeError, ValueError) as exc:
            raise OperationValidationError(
                f"external_task parameter {binding['parameter']!r} must identify a file"
            ) from exc
        if file_id in requested:
            raise OperationValidationError(
                "external_task input artifact parameters must identify distinct files"
            )
        requested[file_id] = binding

    files = {
        file.id: file
        for file in session.exec(
            select(FileAsset)
            .where(col(FileAsset.id).in_(requested))
            .where(col(FileAsset.project_id) == run.project_id)
            .where(col(FileAsset.tenant_id) == run.tenant_id)
            .where(col(FileAsset.deleted_at).is_(None))
            .where(branch_scope_clause(FileAsset))
        ).all()
    }
    if set(files) != set(requested):
        raise OperationValidationError(
            "one or more external_task input files are missing or outside the operation scope"
        )

    total_bytes = 0
    artifacts: list[ExternalTaskInputArtifact] = []
    for file_id, binding in requested.items():
        file = files[file_id]
        if not file.blob_key or not file.content_hash or not _SHA256.fullmatch(file.content_hash):
            raise OperationValidationError(
                f"external_task input file {file.filename!r} lacks complete SHA-256 provenance"
            )
        if file.size_bytes <= 0:
            raise OperationValidationError(
                f"external_task input file {file.filename!r} must not be empty"
            )
        if not valid_artifact_content_type(file.content_type):
            raise OperationValidationError(
                f"external_task input file {file.filename!r} has an invalid content type"
            )
        allowed_types = binding["content_types"]
        if allowed_types and file.content_type not in allowed_types:
            raise OperationValidationError(
                f"external_task input file {file.filename!r} has disallowed content type"
            )
        total_bytes += file.size_bytes
        if total_bytes > max_input_bytes:
            raise OperationValidationError(
                "external_task input artifacts exceed the endpoint limit of "
                f"{max_input_bytes} bytes"
            )
        artifacts.append(
            ExternalTaskInputArtifact(
                name=binding["name"],
                file=file,
            )
        )
    return artifacts


def enforce_input_artifact_policy(
    session: Session,
    *,
    run: OntologyOperationRun,
    artifacts: list[ExternalTaskInputArtifact],
) -> None:
    """Authorize and audit each governed file read before external transfer."""

    actor_id = run.approved_by or run.executed_by or run.proposed_by
    for artifact in artifacts:
        try:
            enforce_project_policy(
                session,
                project_id=run.project_id,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
                actor_id=actor_id,
                asset_kind="file",
                asset_id=artifact.file.id,
                disclosure_asset_type="file",
                disclosure_details={
                    "purpose": "external_task_input",
                    "operation_run_id": str(run.id),
                    "adapter_name": artifact.name,
                },
            )
        except ProjectPolicyError as exc:
            raise OperationValidationError(
                "project policy blocked an external_task input file"
            ) from exc


class _BoundedWriter:
    def __init__(
        self,
        destination: BinaryIO,
        *,
        expected_bytes: int,
        cancel_check: Callable[[], None],
    ):
        self.destination = destination
        self.expected_bytes = expected_bytes
        self.cancel_check = cancel_check
        self.bytes_written = 0
        self.digest = hashlib.sha256()

    def write(self, data: bytes) -> int:
        self.cancel_check()
        next_size = self.bytes_written + len(data)
        if next_size > self.expected_bytes:
            raise OperationValidationError(
                "external_task input blob exceeds its governed file size"
            )
        written = self.destination.write(data)
        if written != len(data):
            raise OperationValidationError("external_task input blob staging was incomplete")
        self.bytes_written = next_size
        self.digest.update(data)
        return written


def upload_input_artifacts(
    client: ExternalTaskClient,
    *,
    task_id: str,
    artifacts: list[ExternalTaskInputArtifact],
    object_storage: ObjectStorageBackend | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    storage = object_storage or get_object_storage()
    check_cancelled = cancel_check or (lambda: None)
    payloads: list[dict[str, Any]] = []
    for artifact in artifacts:
        check_cancelled()
        with tempfile.TemporaryFile(mode="w+b") as staged:
            writer = _BoundedWriter(
                staged,
                expected_bytes=artifact.file.size_bytes,
                cancel_check=check_cancelled,
            )
            downloaded = storage.download_to(artifact.file.blob_key, writer)  # type: ignore[arg-type]
            if downloaded != artifact.file.size_bytes or writer.bytes_written != downloaded:
                raise OperationValidationError(
                    f"external_task input file {artifact.file.filename!r} size changed in storage"
                )
            if writer.digest.hexdigest() != artifact.file.content_hash:
                raise OperationValidationError(
                    f"external_task input file {artifact.file.filename!r} hash changed in storage"
                )
            staged.seek(0)
            payload = artifact.payload()
            client.upload_input(
                task_id=task_id,
                artifact=payload,
                source=_read_chunks(staged, cancel_check=check_cancelled),
            )
            payloads.append(payload)
    return payloads


def _read_chunks(
    source: BinaryIO,
    *,
    cancel_check: Callable[[], None],
    chunk_bytes: int = 1024 * 1024,
) -> Iterator[bytes]:
    while True:
        cancel_check()
        chunk = source.read(chunk_bytes)
        if not chunk:
            return
        yield chunk


__all__ = [
    "ExternalTaskInputArtifact",
    "enforce_input_artifact_policy",
    "parse_input_artifact_bindings",
    "resolve_input_artifacts",
    "upload_input_artifacts",
    "valid_artifact_content_type",
]
