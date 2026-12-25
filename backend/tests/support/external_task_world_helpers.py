"""Test helpers for asserting complete external-task world inputs."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import uuid

from sqlmodel import Session

from backend.models.file_asset import FileAsset
from backend.models.knowledge.site_models import SiteModelVersion, SpatialWorldSnapshot
from backend.modules.object_storage import get_object_storage
from backend.modules.ontology.spatial.snapshot_integrity import serialize_spatial_world_snapshot
from backend.scripts.seeds.seed_site_model_demo import _glb
from integrations.isaac_sim.bridge_server import TaskStore


def prepare_site_model_source(session: Session, model: SiteModelVersion) -> bytes:
    source = session.get(FileAsset, model.source_file_id)
    assert source is not None
    assert source.blob_key is not None
    content = _glb(boxes=[(0.0, 0.0, 0.0, 4.0, 3.0, 2.5)])
    source.size_bytes = len(content)
    source.content_hash = hashlib.sha256(content).hexdigest()
    source.content_type = "model/gltf-binary"
    session.add(source)
    get_object_storage().put(source.blob_key, content, content_type=source.content_type)
    return content


def assert_staged_world_assets(
    store: TaskStore,
    *,
    run_id: uuid.UUID,
    snapshot: SpatialWorldSnapshot,
    source_bytes: bytes,
) -> None:
    task_directory = store.get(str(run_id)).directory
    staged_snapshot = (task_directory / "inputs" / "world_snapshot.json").read_bytes()
    assert staged_snapshot == serialize_spatial_world_snapshot(snapshot.snapshot)
    content = (task_directory / "inputs" / "world_assets.tar").read_bytes()
    with tarfile.open(fileobj=io.BytesIO(content), mode="r:") as archive:
        manifest_file = archive.extractfile("manifest.json")
        source_file = archive.extractfile("site_model/source.glb")
        assert manifest_file is not None
        assert source_file is not None
        manifest = json.loads(manifest_file.read())
        assert source_file.read() == source_bytes
    assert manifest["world_snapshot_id"] == str(snapshot.id)
    assert manifest["world_snapshot_hash"] == snapshot.content_hash
    scene = json.loads((task_directory / "world" / "scene.json").read_bytes())
    assert scene["world_snapshot"] == {
        "id": str(snapshot.id),
        "sha256": snapshot.content_hash,
    }
    assert (task_directory / "world" / "site_model" / "source.glb").is_file()


__all__ = ["assert_staged_world_assets", "prepare_site_model_source"]
