"""Installed runtime and nested source pins at the capability boundary."""

import hashlib
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from lodge_runner_host import inference
from lodge_runner_host.inference_services import InferenceService
from lodge_runner_host.tests.test_inference import _service


@pytest.mark.parametrize("mismatch", ["package", "source", "new_source"])
def test_changed_environment_or_source_cannot_advertise_or_receive_inputs(
    tmp_path, monkeypatch, mismatch
):
    import uuid

    service = _service(tmp_path)
    monkeypatch.setattr(service, "_process_matches", lambda: True)
    metadata = {
        "data": [{"id": "example-model"}],
        "metadata": {
            "encoder_runtime": {
                "artifact_sha256": service.aggregate_sha256,
                "dimension": 2,
                "max_length": 4096,
                "runtime": "sentence_transformers_direct_torch",
                "runtime_versions": {
                    "torch": "2.13.0",
                    "transformers": "5.14.1",
                    "sentence-transformers": "5.6.0",
                },
            }
        },
    }
    real = httpx.Client

    def response(request):
        return (
            httpx.Response(200, text="lodge_m2_active_requests 0\n")
            if request.url.path == "/metrics"
            else httpx.Response(200, json=metadata)
        )

    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: real(**kwargs, transport=httpx.MockTransport(response))
    )
    assert service.capability()["available"] is True
    if mismatch == "package":
        metadata["metadata"]["encoder_runtime"]["runtime_versions"]["torch"] = "unapproved-version"
    elif mismatch == "source":
        (service.runtime_source_dir / "server.py").write_text(
            "# different serving implementation\n"
        )
    else:
        (service.runtime_source_dir / "injected.py").write_text("# unreviewed module\n")
    monkeypatch.setattr(
        inference, "_run", lambda *args: pytest.fail("mismatched runtime must not receive inputs")
    )
    rows = [{"text": "protected input"}]
    payload = json.dumps(
        {"rows": rows}, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    claim = {
        "request_id": str(uuid.uuid4()),
        "identity": service.identity,
        "rows": rows,
        "lease_token": "private-lease",
        "input_sha256": hashlib.sha256(payload).hexdigest(),
    }
    delivered = []
    client = SimpleNamespace(inference_request=lambda *args: delivered.append(args))
    inference.run_inference(claim, [service], client, threading.Event(), tmp_path / "work")
    assert delivered[0][2]["outcome"] == "failed"
    assert delivered[0][2]["response"]["code"] == "runner_identity_invalid"


@pytest.mark.parametrize("sampler,expected", [("0", True), ("1", False)])
def test_non_blackwell_sampler_uses_actual_startup_environment(
    tmp_path, monkeypatch, sampler, expected
):
    service = _service(tmp_path, "resolution_scorer")
    monkeypatch.setattr(service, "_process_matches", lambda: True)
    monkeypatch.setattr(
        "lodge_runner_host.inference_services.serving_gpu_available", lambda *args: True
    )
    monkeypatch.setattr("lodge_runner_host.inference_services.listener_pid", lambda url: 4400)
    read = Path.read_bytes
    monkeypatch.setattr(
        Path,
        "read_bytes",
        lambda path: (
            f"VLLM_USE_FLASHINFER_SAMPLER={sampler}\0UNRELATED_SECRET=never-retained\0".encode()
            if str(path) == "/proc/4400/environ"
            else read(path)
        ),
    )
    metadata = {
        "model_meta_sha256": "a" * 64,
        "model_id": "example-model",
        "render_version": 7,
        "prompt_contract": "complete-context-v1",
        "max_length": 8192,
        "oversize_policy": "lossless_anchored_windows_v1",
        "runtime_versions": {"torch": "2.13.0", "transformers": "5.14.1", "vllm": "0.26.0"},
        "device": {"type": "cuda", "cuda_runtime": "13.0"},
        "legacy_blackwell_sampler_workaround": False,
    }
    real = httpx.Client

    def respond(request):
        return (
            httpx.Response(200, text="lodge_m3_active_requests 0\n")
            if request.url.path == "/metrics"
            else httpx.Response(200, json=metadata)
        )

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real(**kw, transport=httpx.MockTransport(respond))
    )
    capability = service.capability()
    assert capability["available"] is expected
    assert capability["unavailable_reason"] == (None if expected else "identity_invalid")
    assert "never-retained" not in repr(service)


def test_non_python_specification_and_model_files_can_live_under_pinned_source(
    tmp_path, monkeypatch
):
    original = _service(tmp_path)
    source = original.runtime_source_dir
    model = source / "model"
    (tmp_path / "model").rename(model)
    spec = source / "specification.json"
    (tmp_path / "specification.json").rename(spec)
    relative = b"server.py"
    source_hash = hashlib.sha256(
        len(relative).to_bytes(4, "big") + relative + (source / "server.py").read_bytes()
    ).hexdigest()
    service = InferenceService.load(
        {
            "url": original.base_url,
            "token_env": "TEST_MODEL_TOKEN",
            "specification_file": str(spec),
            "specification_sha256": hashlib.sha256(spec.read_bytes()).hexdigest(),
            "model_dir": str(model),
            "runtime_source_dir": str(source),
            "runtime_source_sha256": source_hash,
        },
        {"TEST_MODEL_TOKEN": "private-service-token"},
    )
    monkeypatch.setattr(service, "_process_matches", lambda: True)
    metadata = {
        "data": [{"id": "example-model"}],
        "metadata": {
            "encoder_runtime": {
                "artifact_sha256": service.aggregate_sha256,
                "dimension": 2,
                "max_length": 4096,
                "runtime": "sentence_transformers_direct_torch",
                "runtime_versions": {
                    "torch": "2.13.0",
                    "transformers": "5.14.1",
                    "sentence-transformers": "5.6.0",
                },
            }
        },
    }
    real = httpx.Client

    def respond(request):
        return (
            httpx.Response(200, text="lodge_m2_active_requests 0\n")
            if request.url.path == "/metrics"
            else httpx.Response(200, json=metadata)
        )

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real(**kw, transport=httpx.MockTransport(respond))
    )
    assert service.capability()["available"] is True
