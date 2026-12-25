from __future__ import annotations

import hashlib
import json
import uuid

import pytest

from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.modeling import serving_artifacts


class _Storage:
    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        self.objects = dict(objects or {})

    def get(self, key: str) -> bytes:
        return self.objects[key]

    def exists(self, key: str) -> bool:
        return key in self.objects

    def stored_size(self, key: str) -> int:
        return len(self.objects[key])

    def download_to(self, key: str, destination: object) -> int:
        return destination.write(self.objects[key])  # type: ignore[attr-defined]

    def put(self, key: str, data: object, **_kwargs: object) -> None:
        self.objects[key] = data.read()  # type: ignore[attr-defined]

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)


class _TenantCheckingStorage(_Storage):
    def __init__(self, tenant_id: uuid.UUID, objects: dict[str, bytes]) -> None:
        super().__init__(objects)
        self.tenant_id = tenant_id

    def download_to(self, key: str, destination: object) -> int:
        assert get_tenant_id() == self.tenant_id
        return super().download_to(key, destination)


def test_publish_serving_bundle_verifies_and_tenant_scopes_every_byte(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid.uuid4()
    artifact = b"verified-model"
    artifact_key = "models/m3/model.safetensors"
    manifest_key = "models/deployments/deployment/manifest.json"
    artifact_hash = hashlib.sha256(artifact).hexdigest()
    manifest = {
        "artifact": {
            "storage_key": artifact_key,
            "url": "https://example.invalid/model",
            "sha256": artifact_hash,
            "size_bytes": len(artifact),
        }
    }
    manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    source = _TenantCheckingStorage(
        tenant_id,
        {artifact_key: artifact, manifest_key: manifest_bytes},
    )
    target = _Storage()
    monkeypatch.setattr(serving_artifacts, "get_object_storage", lambda: source)
    monkeypatch.setattr(serving_artifacts, "_raw_serving_storage", lambda: target)
    monkeypatch.setattr(
        serving_artifacts,
        "serving_blob_url",
        lambda scoped_tenant, key, _sha256: f"https://storage/{scoped_tenant}/{key}",
    )

    url = serving_artifacts.publish_serving_bundle(
        tenant_id=tenant_id,
        manifest_key=manifest_key,
        manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
    )

    assert url == f"https://storage/{tenant_id}/{manifest_key}"
    assert (
        target.objects[
            serving_artifacts.serving_storage_key(tenant_id, artifact_key, artifact_hash)
        ]
        == artifact
    )
    assert (
        target.objects[
            serving_artifacts.serving_storage_key(
                tenant_id, manifest_key, hashlib.sha256(manifest_bytes).hexdigest()
            )
        ]
        == manifest_bytes
    )


def test_publish_serving_bundle_rejects_corrupt_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid.uuid4()
    manifest_key = "models/deployments/deployment/manifest.json"
    manifest = {
        "artifact": {
            "storage_key": "models/m2/model.safetensors",
            "url": "https://example.invalid/model",
            "sha256": "a" * 64,
            "size_bytes": 3,
        }
    }
    manifest_bytes = json.dumps(manifest).encode()
    source = _Storage(
        {manifest_key: manifest_bytes, "models/m2/model.safetensors": b"bad"}
    )
    monkeypatch.setattr(serving_artifacts, "get_object_storage", lambda: source)
    monkeypatch.setattr(serving_artifacts, "_raw_serving_storage", _Storage)

    with pytest.raises(
        serving_artifacts.ModelServingArtifactError,
        match="failed integrity verification",
    ):
        serving_artifacts.publish_serving_bundle(
            tenant_id=tenant_id,
            manifest_key=manifest_key,
            manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        )
