"""Standard model downloads preserve every byte and refuse unsafe content."""

import hashlib
import json
import uuid

import httpx
import pytest

from lodge_runner_host.config import ConfigError
from lodge_runner_host.inference_services import InferenceService
from lodge_runner_host.standard_models import download_model


def test_downloads_complete_ranges_and_preserves_reviewed_specification(tmp_path):
    model_id = str(uuid.uuid4())
    payload = b"a" * (8 * 1024 * 1024) + b"complete ending"
    digest = hashlib.sha256(payload).hexdigest()
    spec = {
        "role": "entity_extractor",
        "served_model_id": "reviewed-m1",
        "artifact_sha256": digest,
        "runtime_identity_sha256": "f" * 64,
        "environment_lock": {"python": "3.12"},
        "manifest": {
            "files": [{"path": "adapter/weights", "sha256": digest, "size_bytes": len(payload)}]
        },
    }
    encoded = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ranges = []

    def respond(request):
        if request.url.path.endswith("/standard-models"):
            return httpx.Response(200, json=[{"id": model_id, "specification": spec}])
        start, end = (int(value) for value in request.headers["range"][6:].split("-"))
        ranges.append((start, end))
        return httpx.Response(
            206,
            headers={
                "Content-Range": f"bytes {start}-{end}/{len(payload)}",
                "X-Content-SHA256": digest,
            },
            content=payload[start : end + 1],
        )

    destination = tmp_path / "standard"
    source = tmp_path / "source"
    service = source / "training/extractor/serving/server.py"
    service.parent.mkdir(parents=True)
    service.write_text("# reviewed serving source\n")
    with httpx.Client(
        base_url="https://lodge.test", transport=httpx.MockTransport(respond)
    ) as client:
        download_model(
            client,
            model_id,
            hashlib.sha256(encoded).hexdigest(),
            destination,
            source_dir=source,
            port=12345,
        )
    assert (destination / "model/adapter/weights").read_bytes() == payload
    assert (destination / "specification.json").read_bytes() == encoded
    assert ranges == [(0, 8 * 1024 * 1024 - 1), (8 * 1024 * 1024, len(payload) - 1)]
    config = json.loads((destination / "inference.json").read_text())
    service = InferenceService.load(
        config["services"][0], {"LODGE_M1_SERVING_TOKEN": "local-service-token"}
    )
    assert service.identity["artifact_sha256"] == digest


def test_refuses_changed_bytes_and_leaves_no_partial_model(tmp_path):
    model_id = str(uuid.uuid4())
    digest = hashlib.sha256(b"good").hexdigest()
    spec = {"manifest": {"files": [{"path": "weights", "sha256": digest, "size_bytes": 4}]}}
    encoded = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()

    def respond(request):
        if request.url.path.endswith("/standard-models"):
            return httpx.Response(200, json=[{"id": model_id, "specification": spec}])
        return httpx.Response(
            206,
            headers={"Content-Range": "bytes 0-3/4", "X-Content-SHA256": digest},
            content=b"evil",
        )

    destination = tmp_path / "standard"
    with httpx.Client(
        base_url="https://lodge.test", transport=httpx.MockTransport(respond)
    ) as client:
        with pytest.raises(ConfigError, match="failed verification"):
            download_model(client, model_id, hashlib.sha256(encoded).hexdigest(), destination)
    assert not destination.exists()
