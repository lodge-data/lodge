"""Validation and storage primitives for project-owned 3D Tiles archives."""

from __future__ import annotations

import io
import json
import mimetypes
import posixpath
import re
import stat
import uuid
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Callable
from urllib.parse import urlsplit

from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.object_storage.cleanup import delete_written_keys

MAX_ARCHIVE_ENTRIES = 10_000
MAX_EXPANDED_BYTES = 256 * 1024 * 1024
ALLOWED_SUFFIXES = {
    ".json",
    ".b3dm",
    ".pnts",
    ".i3dm",
    ".cmpt",
    ".glb",
    ".gltf",
    ".bin",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
}


class SiteModelArchiveError(ValueError):
    pass


_VISUAL_NODE_NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


@dataclass(frozen=True)
class ValidatedSiteModelArchive:
    root: str
    entries: dict[str, bytes]
    copyright: str | None


def _non_embedded_gltf_uris(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "uri" and isinstance(child, str) and not child.startswith("data:"):
                found.append(child)
            else:
                found.extend(_non_embedded_gltf_uris(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_non_embedded_gltf_uris(child))
    return found


def _glb_document(data: bytes) -> dict[str, Any]:
    if len(data) > MAX_EXPANDED_BYTES:
        raise SiteModelArchiveError("Expanded site model exceeds 256 MB")
    if len(data) < 20 or data[:4] != b"glTF":
        raise SiteModelArchiveError("Site model must be a valid binary glTF file")
    declared_length = int.from_bytes(data[8:12], "little")
    if int.from_bytes(data[4:8], "little") != 2 or declared_length != len(data):
        raise SiteModelArchiveError("Site model must be a valid glTF 2.0 binary")
    json_length = int.from_bytes(data[12:16], "little")
    if data[16:20] != b"JSON" or json_length <= 0 or 20 + json_length > len(data):
        raise SiteModelArchiveError("Site model must contain a valid glTF JSON chunk")
    try:
        document = json.loads(data[20 : 20 + json_length].rstrip(b" \x00"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SiteModelArchiveError("Site model contains invalid glTF JSON") from exc
    asset = document.get("asset") if isinstance(document, dict) else None
    if not isinstance(asset, dict) or str(asset.get("version")) != "2.0":
        raise SiteModelArchiveError("Site model must declare glTF asset version 2.0")
    if _non_embedded_gltf_uris(document):
        raise SiteModelArchiveError("Binary glTF site models must be self-contained")
    return document


def glb_visual_node_paths(data: bytes) -> list[list[str]]:
    """Return unambiguous named scene-node paths that Three.js can address."""

    document = _glb_document(data)
    raw_nodes = document.get("nodes", [])
    scenes = document.get("scenes", [])
    active_scene_index = document.get("scene", 0)
    if (
        not isinstance(raw_nodes, list)
        or not isinstance(scenes, list)
        or isinstance(active_scene_index, bool)
        or not isinstance(active_scene_index, int)
        or not 0 <= active_scene_index < len(scenes)
        or not isinstance(scenes[active_scene_index], dict)
    ):
        raise SiteModelArchiveError("Site model must contain one addressable glTF scene")
    names: list[str | None] = []
    for index, node in enumerate(raw_nodes):
        if not isinstance(node, dict):
            raise SiteModelArchiveError("Site model contains an invalid glTF node")
        raw_name = node.get("name", f"node_{index}")
        names.append(
            raw_name
            if isinstance(raw_name, str) and _VISUAL_NODE_NAME.fullmatch(raw_name)
            else None
        )
    name_counts = Counter(name for name in names if name is not None)
    duplicates = {name for name, count in name_counts.items() if count > 1}
    roots = scenes[active_scene_index].get("nodes", [])
    if not isinstance(roots, list):
        raise SiteModelArchiveError("Site model scene roots are invalid")
    paths: list[list[str]] = []
    visiting: set[int] = set()

    def visit(index: object, parent: list[str]) -> None:
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(raw_nodes):
            raise SiteModelArchiveError("Site model references an invalid glTF node")
        if index in visiting:
            raise SiteModelArchiveError("Site model node hierarchy contains a cycle")
        name = names[index]
        if name is None or name in duplicates:
            return
        if len(parent) >= 32:
            raise SiteModelArchiveError("Site model node hierarchy exceeds 32 named levels")
        path = [*parent, name]
        paths.append(path)
        children = raw_nodes[index].get("children", [])
        if not isinstance(children, list):
            raise SiteModelArchiveError("Site model node children are invalid")
        visiting.add(index)
        for child in children:
            visit(child, path)
        visiting.remove(index)

    for root in roots:
        visit(root, [])
    return paths


def site_model_archive_from_glb(data: bytes) -> ValidatedSiteModelArchive:
    """Wrap one binary glTF scene in the same governed asset contract as tiles.

    A room scan is commonly exported as one GLB. Requiring a user to author a
    3D Tiles manifest and ZIP for that single local scene adds ceremony, not
    safety. The generated root is intentionally local (no earth transform), so
    geographic rendering must continue to admit only ``3d-tiles`` models.
    """

    _glb_document(data)
    tileset = {
        "asset": {"version": "1.1"},
        "geometricError": 0,
        "root": {
            "boundingVolume": {"sphere": [0, 0, 0, 1]},
            "geometricError": 0,
            "content": {"uri": "model.glb"},
        },
    }
    return ValidatedSiteModelArchive(
        root="tileset.json",
        entries={
            "tileset.json": json.dumps(tileset, separators=(",", ":")).encode(),
            "model.glb": data,
        },
        copyright=None,
    )


def _safe_archive_path(raw: str) -> str:
    if "\\" in raw or raw.startswith("/"):
        raise SiteModelArchiveError(f"Unsafe archive path: {raw!r}")
    path = PurePosixPath(raw)
    if not raw or any(part in {"", ".", ".."} for part in path.parts):
        raise SiteModelArchiveError(f"Unsafe archive path: {raw!r}")
    normalized = str(path)
    if path.suffix.lower() not in ALLOWED_SUFFIXES:
        raise SiteModelArchiveError(f"Unsupported file in 3D Tiles archive: {raw}")
    return normalized


def _referenced_path(document_path: str, uri: str) -> str:
    parsed = urlsplit(uri)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or uri.startswith("/"):
        raise SiteModelArchiveError(f"3D Tiles content URI must be archive-relative: {uri!r}")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(document_path), parsed.path))
    if resolved == ".." or resolved.startswith("../"):
        raise SiteModelArchiveError(f"3D Tiles content URI escapes the archive: {uri!r}")
    return resolved


def _content_uris(node: Any) -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key in {"content", "contents"}:
                values = value if isinstance(value, list) else [value]
                for content in values:
                    if isinstance(content, dict):
                        uri = content.get("uri", content.get("url"))
                        if isinstance(uri, str):
                            found.append(uri)
            found.extend(_content_uris(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_content_uris(value))
    return found


def validate_site_model_archive(data: bytes) -> ValidatedSiteModelArchive:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError) as exc:
        raise SiteModelArchiveError("Site model must be a valid ZIP archive") from exc
    infos = [entry for entry in archive.infolist() if not entry.is_dir()]
    if not infos or len(infos) > MAX_ARCHIVE_ENTRIES:
        raise SiteModelArchiveError(f"Archive must contain 1-{MAX_ARCHIVE_ENTRIES} files")
    expanded = sum(entry.file_size for entry in infos)
    if expanded > MAX_EXPANDED_BYTES:
        raise SiteModelArchiveError("Expanded site model exceeds 256 MB")
    entries: dict[str, bytes] = {}
    actual_expanded = 0
    for entry in infos:
        if entry.flag_bits & 0x1:
            raise SiteModelArchiveError("Encrypted ZIP entries are not supported")
        mode = entry.external_attr >> 16
        if mode and stat.S_ISLNK(mode):
            raise SiteModelArchiveError("Symbolic links are not allowed in site models")
        path = _safe_archive_path(entry.filename)
        if path in entries:
            raise SiteModelArchiveError(f"Duplicate archive path: {path}")
        chunks: list[bytes] = []
        with archive.open(entry, "r") as stream:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                actual_expanded += len(chunk)
                if actual_expanded > MAX_EXPANDED_BYTES:
                    raise SiteModelArchiveError("Expanded site model exceeds 256 MB")
                chunks.append(chunk)
        entries[path] = b"".join(chunks)
    roots = [path for path in entries if path == "tileset.json" or path.endswith("/tileset.json")]
    if len(roots) != 1:
        raise SiteModelArchiveError("Archive must contain exactly one tileset.json root")
    root = roots[0]
    documents = [path for path in entries if path.endswith(".json")]
    copyright_value: str | None = None
    for path in documents:
        try:
            document = json.loads(entries[path])
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise SiteModelArchiveError(f"Invalid JSON document: {path}") from exc
        if not isinstance(document, dict):
            raise SiteModelArchiveError(f"3D Tiles JSON must be an object: {path}")
        if path == root:
            if not isinstance(document.get("root"), dict) or not isinstance(
                document.get("asset"), dict
            ):
                raise SiteModelArchiveError("tileset.json must contain asset and root objects")
            declared = document["asset"].get("copyright")
            copyright_value = declared.strip()[:512] if isinstance(declared, str) else None
        for uri in _content_uris(document):
            target = _referenced_path(path, uri)
            if target not in entries:
                raise SiteModelArchiveError(f"Missing referenced 3D Tiles content: {target}")
    return ValidatedSiteModelArchive(root=root, entries=entries, copyright=copyright_value)


def site_model_object_key(model_id: uuid.UUID, path: str) -> str:
    return f"site-models/{model_id}/{path}"


def store_validated_site_model(
    storage: ObjectStorageBackend,
    *,
    model_id: uuid.UUID,
    archive: ValidatedSiteModelArchive,
    cancelled: Callable[[], bool],
    on_progress: Callable[[int, int], None],
) -> list[str]:
    written: list[str] = []
    total = len(archive.entries)
    try:
        for completed, (path, payload) in enumerate(sorted(archive.entries.items()), 1):
            if cancelled():
                raise InterruptedError("Site model validation cancelled")
            key = site_model_object_key(model_id, path)
            storage.put(key, payload, content_type=mimetypes.guess_type(path)[0])
            written.append(key)
            on_progress(completed, total)
    except Exception:
        delete_written_keys(storage, written)
        raise
    return written


__all__ = [
    "SiteModelArchiveError",
    "ValidatedSiteModelArchive",
    "glb_visual_node_paths",
    "site_model_object_key",
    "site_model_archive_from_glb",
    "store_validated_site_model",
    "validate_site_model_archive",
]
