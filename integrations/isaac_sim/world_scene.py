"""Verify and materialize a Lodge world bundle for an external runtime."""

from __future__ import annotations

import hashlib
import json
import os
import struct
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

try:
    from .world_scene_model import assemble_scene as _assemble_scene
    from .world_scene_model import role_entity
    from .world_scene_validation import (
        asset_path as _asset_path,
    )
    from .world_scene_validation import (
        is_sha256 as _sha256,
    )
    from .world_scene_validation import (
        uuid_string as _uuid,
    )
except ImportError:
    from world_scene_model import assemble_scene as _assemble_scene
    from world_scene_model import role_entity
    from world_scene_validation import (
        asset_path as _asset_path,
    )
    from world_scene_validation import (
        is_sha256 as _sha256,
    )
    from world_scene_validation import (
        uuid_string as _uuid,
    )

ASSET_SCHEMA = "lodge.spatial-world-assets.v1"
SNAPSHOT_NAME = "world_snapshot.json"
ASSET_NAME = "world_assets.tar"
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_WORLD_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 100_000


def materialize_world_scene(request_path: Path) -> dict[str, Any]:
    """Build one verified, simulator-neutral scene beside an external task request."""

    task_root = request_path.resolve().parent
    request = _json_object(request_path.read_bytes(), label="external task request")
    snapshot_declaration = _declared_input(request, SNAPSHOT_NAME)
    asset_declaration = _declared_input(request, ASSET_NAME)
    snapshot_path = _input_path(task_root, snapshot_declaration)
    archive_path = _input_path(task_root, asset_declaration)
    snapshot_bytes = snapshot_path.read_bytes()
    _verify_declared_bytes(snapshot_bytes, snapshot_declaration, label="world snapshot")
    snapshot = _json_object(snapshot_bytes, label="world snapshot")
    if _canonical_json(snapshot) != snapshot_bytes:
        raise ValueError("world snapshot is not canonical JSON")

    provenance = request.get("world_snapshot")
    if not isinstance(provenance, dict):
        raise ValueError("external task has no world snapshot provenance")
    snapshot_hash = hashlib.sha256(snapshot_bytes).hexdigest()
    snapshot_id = _uuid(provenance.get("id"), label="world snapshot id")
    site_model_id = _uuid(provenance.get("site_model_id"), label="site-model id")
    if provenance.get("content_hash") != snapshot_hash:
        raise ValueError("world snapshot does not match task provenance")

    world_root = task_root / "world"
    if world_root.is_symlink() or (world_root.exists() and not world_root.is_dir()):
        raise ValueError("world materialization path is unsafe")
    world_root.mkdir(mode=0o700, exist_ok=True)
    manifest, materialized = _materialize_archive(
        archive_path,
        world_root=world_root,
        declaration=asset_declaration,
        snapshot=snapshot,
        snapshot_id=snapshot_id,
        snapshot_hash=snapshot_hash,
        site_model_id=site_model_id,
    )
    scene = _assemble_scene(
        request,
        snapshot=snapshot,
        manifest=manifest,
        materialized=materialized,
        snapshot_id=snapshot_id,
        snapshot_hash=snapshot_hash,
        site_model_id=site_model_id,
    )
    _write_verified(world_root / "scene.json", _canonical_json(scene))
    return scene


def _declared_input(request: dict[str, Any], name: str) -> dict[str, Any]:
    inputs = request.get("input_artifacts")
    matches = [item for item in inputs or [] if isinstance(item, dict) and item.get("name") == name]
    if len(matches) != 1:
        raise ValueError(f"external task must declare exactly one {name}")
    return matches[0]


def _input_path(task_root: Path, declaration: dict[str, Any]) -> Path:
    expected = f"inputs/{declaration.get('name')}"
    if declaration.get("path") != expected:
        raise ValueError("external task input path is invalid")
    path = task_root / expected
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(task_root):
        raise ValueError(f"external task input is unavailable: {expected}")
    return path


def _verify_declared_bytes(content: bytes, declaration: dict[str, Any], *, label: str) -> None:
    if declaration.get("size_bytes") != len(content):
        raise ValueError(f"{label} size does not match its declaration")
    if declaration.get("sha256") != hashlib.sha256(content).hexdigest():
        raise ValueError(f"{label} hash does not match its declaration")


def _materialize_archive(
    archive_path: Path,
    *,
    world_root: Path,
    declaration: dict[str, Any],
    snapshot: dict[str, Any],
    snapshot_id: str,
    snapshot_hash: str,
    site_model_id: str,
) -> tuple[dict[str, Any], dict[str, str]]:
    archive_size = archive_path.stat().st_size
    if archive_size > MAX_WORLD_BYTES:
        raise ValueError("world asset bundle exceeds the materialization limit")
    _verify_declared_file(archive_path, declaration, label="world asset bundle")
    with tarfile.open(archive_path, mode="r:") as archive:
        members = archive.getmembers()
        if not members or len(members) > MAX_ARCHIVE_MEMBERS:
            raise ValueError("world asset bundle has an invalid member count")
        by_name: dict[str, tarfile.TarInfo] = {}
        total_size = 0
        for member in members:
            _validate_member(member)
            if member.name in by_name:
                raise ValueError("world asset bundle contains duplicate paths")
            by_name[member.name] = member
            total_size += member.size
            if total_size > MAX_WORLD_BYTES:
                raise ValueError("world asset bundle expands beyond its byte limit")
        manifest_member = by_name.get("manifest.json")
        if manifest_member is None or manifest_member.size > MAX_MANIFEST_BYTES:
            raise ValueError("world asset bundle has no bounded manifest")
        manifest = _json_object(
            _read_member(archive, manifest_member), label="world asset manifest"
        )
        declarations = _manifest_files(manifest)
        _validate_bundle_identity(
            manifest,
            snapshot=snapshot,
            snapshot_id=snapshot_id,
            snapshot_hash=snapshot_hash,
            site_model_id=site_model_id,
        )
        if set(by_name) != {"manifest.json", *declarations}:
            raise ValueError("world asset bundle members do not match its manifest")
        materialized: dict[str, str] = {}
        for name, expected in declarations.items():
            destination = _safe_destination(world_root, name)
            _materialize_member(
                archive,
                by_name[name],
                destination=destination,
                expected=expected,
            )
            materialized[name] = destination.relative_to(world_root).as_posix()
        return manifest, materialized


def _validate_member(member: tarfile.TarInfo) -> None:
    path = PurePosixPath(member.name)
    if (
        not member.isreg()
        or path.is_absolute()
        or not path.parts
        or any(part in {"", ".", ".."} for part in path.parts)
        or path.as_posix() != member.name
    ):
        raise ValueError("world asset bundle contains an unsafe member")


def _read_member(archive: tarfile.TarFile, member: tarfile.TarInfo) -> bytes:
    source = archive.extractfile(member)
    if source is None:
        raise ValueError(f"world asset bundle member is unreadable: {member.name}")
    content = source.read(member.size + 1)
    if len(content) != member.size:
        raise ValueError(f"world asset bundle member is truncated: {member.name}")
    return content


def _manifest_files(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if manifest.get("schema") != ASSET_SCHEMA:
        raise ValueError("world asset manifest schema is unsupported")
    site_model = manifest.get("site_model")
    geometries = manifest.get("entity_geometries")
    if not isinstance(site_model, dict) or not isinstance(geometries, list):
        raise ValueError("world asset manifest is malformed")
    declarations: dict[str, dict[str, Any]] = {}
    for item in [site_model, *geometries]:
        if not isinstance(item, dict):
            raise ValueError("world asset manifest entry is malformed")
        path = _asset_path(item.get("path"))
        digest = item.get("sha256")
        size = item.get("size_bytes")
        if not _sha256(digest) or not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise ValueError("world asset manifest entry has invalid integrity metadata")
        existing = declarations.get(path)
        declaration = {"sha256": digest, "size_bytes": size}
        if existing is not None and existing != declaration:
            raise ValueError("world asset manifest reuses a path with conflicting integrity")
        declarations[path] = declaration
    return declarations


def _validate_bundle_identity(
    manifest: dict[str, Any],
    *,
    snapshot: dict[str, Any],
    snapshot_id: str,
    snapshot_hash: str,
    site_model_id: str,
) -> None:
    if (
        manifest.get("world_snapshot_id") != snapshot_id
        or manifest.get("world_snapshot_hash") != snapshot_hash
    ):
        raise ValueError("world asset bundle does not match the frozen snapshot")
    site_model = snapshot.get("site_model")
    manifest_site = manifest.get("site_model")
    if not isinstance(site_model, dict) or not isinstance(manifest_site, dict):
        raise ValueError("world snapshot has no site model")
    source = site_model.get("source_file")
    if (
        site_model.get("id") != site_model_id
        or manifest_site.get("id") != site_model_id
        or not isinstance(source, dict)
        or manifest_site.get("sha256") != source.get("content_hash")
        or manifest_site.get("size_bytes") != source.get("size_bytes")
        or manifest_site.get("content_type") != source.get("content_type")
        or manifest_site.get("source_format") != site_model.get("source_format")
        or manifest_site.get("path")
        != (
            "site_model/source.glb"
            if site_model.get("source_format") == "glb"
            else "site_model/source.zip"
        )
    ):
        raise ValueError("world asset bundle site model does not match the snapshot")


def _validate_asset_header(name: str, header: bytes, size: int) -> None:
    if name.endswith(".glb"):
        if len(header) < 12 or header[:4] != b"glTF":
            raise ValueError(f"world GLB asset is invalid: {name}")
        version, declared_size = struct.unpack_from("<II", header, 4)
        if version != 2 or declared_size != size:
            raise ValueError(f"world GLB asset is invalid: {name}")
    elif name.endswith(".zip") and not header.startswith(b"PK"):
        raise ValueError(f"world ZIP asset is invalid: {name}")


def _safe_destination(world_root: Path, name: str) -> Path:
    parts = PurePosixPath(name).parts
    parent = world_root
    for part in parts[:-1]:
        parent /= part
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ValueError("world materialization contains an unsafe directory")
        parent.mkdir(mode=0o700, exist_ok=True)
    destination = parent / parts[-1]
    if not destination.resolve().is_relative_to(world_root.resolve()):
        raise ValueError("world materialization path escapes its task directory")
    return destination


def _write_verified(path: Path, content: bytes) -> None:
    if path.is_symlink():
        raise ValueError(f"world materialization path is unsafe: {path.name}")
    if path.exists():
        if not path.is_file() or path.read_bytes() != content:
            raise ValueError(f"world materialization conflicts with existing content: {path.name}")
        return
    handle = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".world-", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _materialize_member(
    archive: tarfile.TarFile,
    member: tarfile.TarInfo,
    *,
    destination: Path,
    expected: dict[str, Any],
) -> None:
    if member.size != expected["size_bytes"]:
        raise ValueError(f"world asset size mismatch: {member.name}")
    if destination.is_symlink():
        raise ValueError(f"world materialization path is unsafe: {destination.name}")
    if destination.exists():
        if not destination.is_file():
            raise ValueError(f"world materialization conflicts with: {destination.name}")
        _verify_materialized_file(destination, name=member.name, expected=expected)
        return
    source = archive.extractfile(member)
    if source is None:
        raise ValueError(f"world asset bundle member is unreadable: {member.name}")
    handle = tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".world-", delete=False)
    temporary = Path(handle.name)
    digest = hashlib.sha256()
    size = 0
    header = b""
    try:
        with source, handle:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                size += len(block)
                if size > member.size:
                    raise ValueError(f"world asset size mismatch: {member.name}")
                if len(header) < 12:
                    header = (header + block)[:12]
                digest.update(block)
                handle.write(block)
            handle.flush()
            os.fsync(handle.fileno())
        if size != member.size:
            raise ValueError(f"world asset size mismatch: {member.name}")
        if digest.hexdigest() != expected["sha256"]:
            raise ValueError(f"world asset hash mismatch: {member.name}")
        _validate_asset_header(member.name, header, size)
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _verify_materialized_file(
    path: Path,
    *,
    name: str,
    expected: dict[str, Any],
) -> None:
    size = path.stat().st_size
    if size != expected["size_bytes"]:
        raise ValueError(f"world materialization conflicts with: {path.name}")
    with path.open("rb") as source:
        header = source.read(12)
        digest = hashlib.sha256(header)
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != expected["sha256"]:
        raise ValueError(f"world materialization conflicts with: {path.name}")
    _validate_asset_header(name, header, size)


def _verify_declared_file(path: Path, declaration: dict[str, Any], *, label: str) -> None:
    size = path.stat().st_size
    if declaration.get("size_bytes") != size:
        raise ValueError(f"{label} size does not match its declaration")
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    if declaration.get("sha256") != digest.hexdigest():
        raise ValueError(f"{label} hash does not match its declaration")


def _json_object(content: bytes, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is not valid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _canonical_json(value: dict[str, Any]) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("world data is not canonically serializable") from exc


__all__ = ["materialize_world_scene", "role_entity"]
