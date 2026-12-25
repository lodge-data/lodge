"""Attested geometry archives for deployment-owned external tasks."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import tempfile
import uuid
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.file_asset import FileAsset
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.modules.object_storage import ObjectStorageBackend, get_object_storage
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_protocol import ExternalTaskClient
from backend.modules.ontology.operations.external_task_world_inputs import (
    WORLD_ASSETS_CONTENT_TYPE,
    WORLD_ASSETS_INPUT_NAME,
    WORLD_ASSETS_MANIFEST_SCHEMA,
    enforce_world_asset_read,
    upload_world_snapshot,
)
from backend.modules.ontology.spatial.snapshot_integrity import serialize_spatial_world_snapshot


def upload_complete_world_inputs(
    session: Session,
    client: ExternalTaskClient,
    *,
    run: OntologyOperationRun,
    task_id: str,
    snapshot: SpatialWorldSnapshot,
    max_input_bytes: int,
    file_input_bytes: int,
    cancel_check: Callable[[], None],
) -> list[dict[str, Any]]:
    """Stage one snapshot and its geometry bundle under a shared byte budget."""

    snapshot_bytes = len(serialize_spatial_world_snapshot(snapshot.snapshot))
    assets = upload_world_assets(
        session,
        client,
        run=run,
        task_id=task_id,
        snapshot=snapshot,
        max_input_bytes=max_input_bytes,
        other_input_bytes=file_input_bytes + snapshot_bytes,
        cancel_check=cancel_check,
    )
    world = upload_world_snapshot(
        client,
        task_id=task_id,
        snapshot=snapshot,
        max_input_bytes=max_input_bytes,
        other_input_bytes=file_input_bytes + assets["size_bytes"],
        cancel_check=cancel_check,
    )
    return [world, assets]


def upload_world_assets(
    session: Session,
    client: ExternalTaskClient,
    *,
    run: OntologyOperationRun,
    task_id: str,
    snapshot: SpatialWorldSnapshot,
    max_input_bytes: int,
    other_input_bytes: int,
    object_storage: ObjectStorageBackend | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Build and stage the complete geometry archive referenced by a snapshot."""

    check_cancelled = cancel_check or (lambda: None)
    storage = object_storage or get_object_storage()
    files = _resolve_world_asset_files(session, run=run, snapshot=snapshot)
    _enforce_world_asset_policy(session, run=run, files=files.values())
    with tempfile.TemporaryDirectory(prefix="lodge-world-assets-") as temp_dir:
        root = Path(temp_dir)
        manifest, staged_paths = _stage_world_asset_files(
            storage,
            snapshot=snapshot,
            files=files,
            root=root,
            max_bytes=max_input_bytes - other_input_bytes,
            cancel_check=check_cancelled,
        )
        archive = root / WORLD_ASSETS_INPUT_NAME
        _write_archive(archive, manifest=manifest, staged_paths=staged_paths)
        size_bytes = archive.stat().st_size
        if other_input_bytes + size_bytes > max_input_bytes:
            raise OperationValidationError(
                f"external_task inputs exceed the endpoint limit of {max_input_bytes} bytes"
            )
        digest = _sha256_file(archive, cancel_check=check_cancelled)
        payload = {
            "name": WORLD_ASSETS_INPUT_NAME,
            "path": f"inputs/{WORLD_ASSETS_INPUT_NAME}",
            "source_kind": "spatial_world_assets",
            "source_id": str(snapshot.id),
            "filename": WORLD_ASSETS_INPUT_NAME,
            "content_type": WORLD_ASSETS_CONTENT_TYPE,
            "size_bytes": size_bytes,
            "sha256": digest,
        }
        with archive.open("rb") as source:
            client.upload_input(
                task_id=task_id,
                artifact=payload,
                source=_read_stream(source, cancel_check=check_cancelled),
            )
        return payload


def _resolve_world_asset_files(
    session: Session,
    *,
    run: OntologyOperationRun,
    snapshot: SpatialWorldSnapshot,
) -> dict[uuid.UUID, FileAsset]:
    site_model = snapshot.snapshot.get("site_model")
    source_file = site_model.get("source_file") if isinstance(site_model, dict) else None
    if not isinstance(source_file, dict):
        raise OperationValidationError("external task snapshot has no site-model source")
    raw_ids = {source_file.get("id")}
    for entity in snapshot.snapshot.get("entities", []):
        geometry = entity.get("geometry") if isinstance(entity, dict) else None
        if isinstance(geometry, dict) and geometry.get("kind") == "glb":
            raw_ids.add(geometry.get("source_file_id"))
    try:
        file_ids = {uuid.UUID(str(value)) for value in raw_ids}
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(
            "external task snapshot has invalid geometry sources"
        ) from exc
    rows = list(
        session.exec(
            select(FileAsset)
            .where(col(FileAsset.id).in_(file_ids))
            .where(col(FileAsset.project_id) == run.project_id)
            .where(col(FileAsset.tenant_id) == run.tenant_id)
            .where(col(FileAsset.deleted_at).is_(None))
            .where(branch_scope_clause(FileAsset))
        ).all()
    )
    files = {row.id: row for row in rows}
    if set(files) != file_ids:
        raise OperationValidationError("external task geometry source files are unavailable")
    return files


def _enforce_world_asset_policy(
    session: Session,
    *,
    run: OntologyOperationRun,
    files: Iterable[FileAsset],
) -> None:
    actor_id = run.approved_by or run.executed_by or run.proposed_by
    for file in files:
        enforce_world_asset_read(
            session,
            run=run,
            actor_id=actor_id,
            asset_kind="file",
            asset_id=file.id,
            details={"purpose": "external_task_world_geometry"},
        )


def _stage_world_asset_files(
    storage: ObjectStorageBackend,
    *,
    snapshot: SpatialWorldSnapshot,
    files: dict[uuid.UUID, FileAsset],
    root: Path,
    max_bytes: int,
    cancel_check: Callable[[], None],
) -> tuple[dict[str, Any], dict[str, Path]]:
    if max_bytes <= 0:
        raise OperationValidationError("external_task inputs exceed the endpoint limit")
    site_model = snapshot.snapshot["site_model"]
    if site_model.get("id") != str(snapshot.site_model_id):
        raise OperationValidationError("external task snapshot has invalid site-model identity")
    source = site_model["source_file"]
    source_id = uuid.UUID(source["id"])
    source_file = files[source_id]
    _verify_file_declaration(source_file, source)
    source_suffix = ".glb" if site_model.get("source_format") == "glb" else ".zip"
    source_path = f"site_model/source{source_suffix}"
    staged_paths: dict[str, Path] = {}
    consumed = _download_verified(
        storage,
        key=source_file.blob_key,
        destination=root / "site-model-source",
        expected_hash=source_file.content_hash,
        expected_size=source_file.size_bytes,
        max_bytes=max_bytes,
        cancel_check=cancel_check,
    )
    staged_paths[source_path] = root / "site-model-source"
    geometry_manifest: list[dict[str, Any]] = []
    staged_hashes: set[str] = set()
    for entity in snapshot.snapshot["entities"]:
        geometry = entity.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("kind") != "glb":
            continue
        content_hash = geometry.get("source_content_hash")
        binding_id = geometry.get("binding_id")
        storage_path = _validated_geometry_storage_path(
            geometry.get("storage_path"), binding_id=binding_id
        )
        if not _is_sha256(content_hash):
            raise OperationValidationError("external task snapshot has invalid geometry hashes")
        assert isinstance(content_hash, str)
        try:
            geometry_source = files[uuid.UUID(str(geometry.get("source_file_id")))]
        except (KeyError, TypeError, ValueError) as exc:
            raise OperationValidationError(
                "external task snapshot has invalid geometry sources"
            ) from exc
        if geometry_source.content_hash != content_hash:
            raise OperationValidationError("external task geometry changed after capture")
        asset_path = f"entity_geometry/{content_hash}.glb"
        if content_hash not in staged_hashes:
            destination = root / f"geometry-{content_hash}"
            consumed += _download_verified(
                storage,
                key=f"site-models/{snapshot.site_model_id}/{storage_path}",
                destination=destination,
                expected_hash=content_hash,
                expected_size=geometry_source.size_bytes,
                max_bytes=max_bytes - consumed,
                cancel_check=cancel_check,
            )
            staged_paths[asset_path] = destination
            staged_hashes.add(content_hash)
        geometry_manifest.append(
            {
                "entity_id": entity["id"],
                "binding_id": binding_id,
                "path": asset_path,
                "sha256": content_hash,
                "size_bytes": geometry_source.size_bytes,
            }
        )
    return (
        {
            "schema": WORLD_ASSETS_MANIFEST_SCHEMA,
            "world_snapshot_id": str(snapshot.id),
            "world_snapshot_hash": snapshot.content_hash,
            "site_model": {
                "id": str(snapshot.site_model_id),
                "source_format": site_model.get("source_format"),
                "path": source_path,
                "sha256": source_file.content_hash,
                "size_bytes": source_file.size_bytes,
                "content_type": source_file.content_type,
            },
            "entity_geometries": geometry_manifest,
        },
        staged_paths,
    )


def _write_archive(
    destination: Path,
    *,
    manifest: dict[str, Any],
    staged_paths: dict[str, Path],
) -> None:
    manifest_bytes = json.dumps(
        manifest, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    with tarfile.open(destination, "w", format=tarfile.USTAR_FORMAT) as archive:
        archive.addfile(_tar_info("manifest.json", len(manifest_bytes)), io.BytesIO(manifest_bytes))
        for path, source in sorted(staged_paths.items()):
            with source.open("rb") as stream:
                archive.addfile(_tar_info(path, source.stat().st_size), stream)


def _tar_info(path: str, size: int) -> tarfile.TarInfo:
    info = tarfile.TarInfo(path)
    info.size = size
    info.mode = 0o600
    info.mtime = 0
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    return info


class _LimitedHashWriter:
    def __init__(self, destination: BinaryIO, *, max_bytes: int, cancel_check: Callable[[], None]):
        self.destination = destination
        self.max_bytes = max_bytes
        self.cancel_check = cancel_check
        self.bytes_written = 0
        self.digest = hashlib.sha256()

    def write(self, data: bytes) -> int:
        self.cancel_check()
        if self.bytes_written + len(data) > self.max_bytes:
            raise OperationValidationError("external_task inputs exceed the endpoint limit")
        written = self.destination.write(data)
        if written != len(data):
            raise OperationValidationError("external task geometry staging was incomplete")
        self.bytes_written += written
        self.digest.update(data)
        return written


def _download_verified(
    storage: ObjectStorageBackend,
    *,
    key: str | None,
    destination: Path,
    expected_hash: str | None,
    expected_size: int,
    max_bytes: int,
    cancel_check: Callable[[], None],
) -> int:
    if not key or not _is_sha256(expected_hash):
        raise OperationValidationError("external task geometry source lacks provenance")
    with destination.open("xb") as output:
        writer = _LimitedHashWriter(output, max_bytes=max_bytes, cancel_check=cancel_check)
        downloaded = storage.download_to(key, writer)  # type: ignore[arg-type]
    if (
        downloaded != writer.bytes_written
        or downloaded != expected_size
        or writer.digest.hexdigest() != expected_hash
    ):
        raise OperationValidationError("external task geometry source failed verification")
    return downloaded


def _verify_file_declaration(file: FileAsset, declaration: dict[str, Any]) -> None:
    if (
        str(file.id) != declaration.get("id")
        or file.content_hash != declaration.get("content_hash")
        or file.content_type != declaration.get("content_type")
        or file.size_bytes != declaration.get("size_bytes")
    ):
        raise OperationValidationError("external task site-model source changed after capture")


def _validated_geometry_storage_path(value: object, *, binding_id: object) -> str:
    if not isinstance(value, str):
        raise OperationValidationError("external task snapshot has invalid geometry paths")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or len(path.parts) != 2
        or path.parts[0] != "entity-geometries"
        or path.suffix != ".glb"
        or path.name != f"{binding_id}.glb"
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise OperationValidationError("external task snapshot has invalid geometry paths")
    return str(path)


def _sha256_file(path: Path, *, cancel_check: Callable[[], None]) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in _read_stream(source, cancel_check=cancel_check):
            digest.update(chunk)
    return digest.hexdigest()


def _read_stream(
    source: BinaryIO, *, cancel_check: Callable[[], None], chunk_bytes: int = 1024 * 1024
) -> Iterator[bytes]:
    while True:
        cancel_check()
        chunk = source.read(chunk_bytes)
        if not chunk:
            return
        yield chunk


def _is_sha256(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


__all__ = ["upload_complete_world_inputs", "upload_world_assets"]
