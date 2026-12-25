"""Pinned local services, complete context, and independent CPU admission."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from lodge_runner_host import inference
from lodge_runner_host.config import ConfigError
from lodge_runner_host.inference_services import InferenceService, canonical_hash
from lodge_runner_host.runner import RunnerHost
from lodge_runner_host.tests.fakes import make_config


def _service(tmp_path: Path, role="entity_encoder") -> InferenceService:
    model = tmp_path / "model"
    model.mkdir()
    artifact = b"content-addressed-test-artifact"
    (model / "model.bin").write_bytes(artifact)
    source = tmp_path / "source"
    source.mkdir()
    source_file = source / "server.py"
    source_file.write_text("# independently reviewed serving source\n")
    relative = b"server.py"
    source_digest = hashlib.sha256(
        len(relative).to_bytes(4, "big") + relative + source_file.read_bytes()
    ).hexdigest()
    environment = {"python": "3.12", "torch": "2.13.0", "transformers": "5.14.1"}
    if role == "entity_encoder":
        environment.update(sentence_transformers="5.6.0", embedding_dimension=2)
    elif role == "entity_extractor":
        environment.update(
            peft="0.20.0",
            cuda_runtime="13.0",
            max_length=32768,
            served_model_id="example-model",
            prompt_version="er-v9",
        )
    else:
        environment.update(
            runtime="vllm==0.26.0",
            cuda_runtime="13.0",
            VLLM_USE_FLASHINFER_SAMPLER="0",
            max_length=8192,
            served_model_id="example-model",
            render_version=7,
        )
    spec = {
        "role": role,
        "served_model_id": "example-model",
        "artifact_sha256": hashlib.sha256(artifact).hexdigest(),
        "runtime_identity_sha256": "a" * 64,
        "manifest": {
            "embedding_dimension": 2,
            "maximum_sequence_length": 4096,
            "render_version": 7,
            "prompt_contract": "complete-context-v1",
            "prompt_version": "er-v9",
            "files": [
                {
                    "path": "model.bin",
                    "sha256": hashlib.sha256(artifact).hexdigest(),
                    "size_bytes": len(artifact),
                }
            ],
        },
        "environment_lock": environment,
    }
    path = tmp_path / "specification.json"
    path.write_text(json.dumps(spec))
    return InferenceService.load(
        {
            "url": "http://127.0.0.1:8018",
            "token_env": "TEST_MODEL_TOKEN",
            "specification_file": str(path),
            "specification_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "model_dir": str(model),
            "runtime_source_dir": str(source),
            "runtime_source_sha256": source_digest,
        },
        {"TEST_MODEL_TOKEN": "private-service-token"},
    )


def test_extractor_capability_and_complete_request(tmp_path, monkeypatch):
    service = _service(tmp_path, "entity_extractor")
    monkeypatch.setattr(service, "_process_matches", lambda: True)
    monkeypatch.setattr(
        "lodge_runner_host.inference_services.serving_gpu_available", lambda *args: True
    )
    metadata = {
        "model_meta_sha256": "a" * 64,
        "artifact_sha256": service.aggregate_sha256,
        "model_id": "example-model",
        "prompt_version": "er-v9",
        "max_length": 32768,
        "runtime_versions": {"torch": "2.13.0", "transformers": "5.14.1", "peft": "0.20.0"},
        "device": {"cuda_runtime": "13.0"},
    }
    real = httpx.Client

    def response(request):
        if request.url.path == "/metrics":
            return httpx.Response(200, text="lodge_m1_active_requests 0\n")
        return httpx.Response(200, json=metadata)

    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: real(**kwargs, transport=httpx.MockTransport(response))
    )
    assert service.capability()["available"] is True
    messages = [{"role": "user", "content": "document " * 10000}]
    assert inference._input(service, [{"messages": messages}]) == (
        "/extract",
        {"messages": messages},
    )
    with pytest.raises(ValueError, match="one row"):
        inference._input(service, [{"messages": messages}, {"messages": messages}])
    with pytest.raises(ValueError, match="one row"):
        inference._input(service, [{"messages": messages, "extra": "must not disappear"}])
    (service.model_dir / "unreviewed.json").write_text("{}")
    assert service.capability()["unavailable_reason"] == "identity_invalid"


def test_cpu_capability_survives_gpu_busy_and_detects_model_change(tmp_path, monkeypatch):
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
    active = [0]

    def response(request):
        if request.url.path == "/metrics":
            return httpx.Response(200, text=f"lodge_m2_active_requests {active[0]}\n")
        return httpx.Response(200, json=metadata)

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real(
            **kwargs,
            transport=httpx.MockTransport(response),
        ),
    )
    assert service.capability()["available"] is True
    active[0] = 1
    assert service.capability()["unavailable_reason"] == "busy"
    assert "private-service-token" not in repr(service)
    (tmp_path / "model/model.bin").write_bytes(b"tampered")
    assert service.capability()["unavailable_reason"] == "identity_invalid"


@pytest.mark.parametrize(
    "owned,active,available", [(False, 0, False), (True, 1, False), (True, 0, True)]
)
def test_gpu_reservation_and_active_requests_fence_scorer_work(
    tmp_path, monkeypatch, owned, active, available
):
    service = _service(tmp_path, "resolution_scorer")
    monkeypatch.setattr(service, "_process_matches", lambda: True)
    monkeypatch.setattr(
        "lodge_runner_host.inference_services.serving_gpu_available", lambda *args: owned
    )
    metadata = {
        "model_meta_sha256": "a" * 64,
        "model_id": "example-model",
        "render_version": 7,
        "prompt_contract": "complete-context-v1",
        "max_length": 8192,
        "oversize_policy": "lossless_anchored_windows_v1",
        "runtime_versions": {"torch": "2.13.0", "transformers": "5.14.1", "vllm": "0.26.0"},
        "device": {"cuda_runtime": "13.0"},
        "legacy_blackwell_sampler_workaround": True,
    }
    real = httpx.Client

    def request(req):
        assert req.method == "GET"
        if req.url.path == "/metrics":
            return httpx.Response(200, text=f"lodge_m3_active_requests {active}\n")
        assert req.url.path == "/meta"
        return httpx.Response(200, json=metadata)

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: real(**kw, transport=httpx.MockTransport(request))
    )
    capability = service.capability()
    assert capability["available"] is available
    assert capability["unavailable_reason"] == (None if available else "busy")


@pytest.mark.parametrize(
    "device,model,python_version,valid",
    [
        ("cpu", "model", "3.12.13", True),
        ("cuda", "model", "3.12.13", False),
        ("cpu", "other", "3.12.13", False),
        ("cpu", "model", "3.11.9", False),
    ],
)
def test_listener_must_serve_the_pinned_model_on_the_declared_device(
    tmp_path, monkeypatch, device, model, python_version, valid
):
    service = _service(tmp_path)
    monkeypatch.setattr("lodge_runner_host.inference_services.listener_pid", lambda url: 4400)
    original = Path.read_bytes

    def contents(path):
        if str(path) == "/proc/4400/cmdline":
            return "\0".join(
                [
                    "python",
                    "-m",
                    "training.m2.serving.server",
                    "--model-dir",
                    str(tmp_path / model),
                    "--device",
                    device,
                    "",
                ]
            ).encode()
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", contents)
    resolve = Path.resolve
    monkeypatch.setattr(
        Path,
        "resolve",
        lambda path, **kwargs: (
            service.runtime_source_dir if str(path) == "/proc/4400/cwd" else resolve(path, **kwargs)
        ),
    )
    monkeypatch.setattr(
        "lodge_runner_host.inference_services.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout=f"Python {python_version}\n"),
    )
    assert service._process_matches() is valid


def test_capability_refuses_a_different_service_process_before_disclosing_inputs(
    tmp_path, monkeypatch
):
    service = _service(tmp_path)
    monkeypatch.setattr(service, "_process_matches", lambda: False)
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: pytest.fail("wrong service process must be refused")
    )
    assert service.capability()["unavailable_reason"] == "identity_invalid"


def test_model_pin_and_loopback_origin_are_required(tmp_path):
    service = _service(tmp_path)
    path = tmp_path / "specification.json"
    config = {
        "url": "https://untrusted.example",
        "token_env": "TOKEN",
        "specification_file": str(path),
        "specification_sha256": "0" * 64,
        "model_dir": str(tmp_path / "model"),
    }
    with pytest.raises(ConfigError, match="loopback"):
        InferenceService.load(config, {"TOKEN": "never-log-this"})
    config["url"] = service.base_url
    with pytest.raises(ConfigError, match="independent pin"):
        InferenceService.load(config, {"TOKEN": "never-log-this"})
    assert service.identity["manifest_sha256"] == canonical_hash(service.specification["manifest"])


def test_m3_forwards_complete_identity_evidence_and_retains_provider_response(
    tmp_path, monkeypatch
):
    service = _service(tmp_path, "resolution_scorer")
    evidence = "full context " * 12_000
    captured = []
    result = {"results": [{"outcome": "distinct", "confidence": 0.99, "audit": "complete"}]}

    def handle(request):
        captured.append(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer private-service-token"
        return httpx.Response(200, json=result)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: real(
            **kwargs,
            transport=httpx.MockTransport(handle),
        ),
    )
    claim = {
        "request_id": "request",
        "deployment_id": "deployment",
        "model_version_id": "version",
        "deadline": (datetime.now(timezone.utc) + timedelta(seconds=10)).isoformat(),
        "rows": [{"left_text": "left", "right_text": "right", "identity_evidence": evidence}],
    }
    outcome, response = asyncio.run(inference._forward(service, claim))
    assert outcome == "succeeded"
    assert captured == [{"pairs": [["left", "right", evidence]]}]
    assert response["provider_response"] == result
    assert response["predictions"][0]["audit"] == "complete"


def test_runner_accepts_cpu_inference_when_global_gpu_unavailable(tmp_path, monkeypatch):
    config = make_config(tmp_path)
    capability = {"identity": {"runtime_kind": "lodge_m2_encoder"}, "available": True}
    service = SimpleNamespace(capability=lambda lock: capability)
    received = []
    claim = {"kind": "inference", "request_id": "test"}

    class Client:
        base_url = "https://lodge.test"

        def claim(self, labels, version, *, available, inference_capabilities):
            assert available is False
            assert inference_capabilities == [capability]
            return claim

    @contextmanager
    def busy(config):
        yield False

    monkeypatch.setattr("lodge_runner_host.runner.reserve_capacity", busy)
    monkeypatch.setattr("lodge_runner_host.runner.load_inference_services", lambda *args: [service])
    monkeypatch.setattr(
        "lodge_runner_host.runner.run_inference", lambda *args: received.append(args[0])
    )
    assert RunnerHost(config, Client(), threading.Event()).run() == 0
    assert received == [claim]


def test_claimed_identity_is_rechecked_before_any_model_input_is_forwarded(tmp_path, monkeypatch):
    import uuid

    service = _service(tmp_path)
    monkeypatch.setattr(
        service,
        "capability",
        lambda lock: {
            "available": False,
            "unavailable_reason": "identity_invalid",
        },
    )
    monkeypatch.setattr(
        inference,
        "_run",
        lambda *args: pytest.fail("changed identity must not receive model input"),
    )
    rows = [{"text": "complete protected input"}]
    claim = {
        "request_id": str(uuid.uuid4()),
        "identity": service.identity,
        "rows": rows,
        "lease_token": "private-lease",
        "input_sha256": hashlib.sha256(
            json.dumps(
                {"rows": rows}, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode()
        ).hexdigest(),
    }
    delivered = []
    client = SimpleNamespace(inference_request=lambda *args: delivered.append(args))
    inference.run_inference(claim, [service], client, threading.Event(), tmp_path / "work")
    assert delivered[0][1] == "complete"
    assert delivered[0][2]["outcome"] == "failed"
    assert delivered[0][2]["response"]["code"] == "runner_identity_invalid"


def test_local_inputs_match_managed_azure_normalization_without_dropping_context(tmp_path):
    from lodge_model_serving.managed_runtime import ManagedModelRuntime

    service = _service(tmp_path)
    captured = []
    runtime = SimpleNamespace(embed=lambda values: captured.append(values) or [[] for _ in values])
    canonical = ManagedModelRuntime({"runtime": {"kind": "lodge_m2_encoder"}}, runtime, loaded_ms=0)
    canonical.predict([{"text": 23}])
    assert inference._input(service, [{"text": 23}])[1]["input"] == captured.pop()
    service.identity["runtime_kind"] = "lodge_m3_resolver"
    rows = [{"left_text": 12, "right_text": "complete right", "identity_evidence": None}]
    runtime = SimpleNamespace(score=lambda values: captured.append(values) or [{} for _ in values])
    canonical = ManagedModelRuntime(
        {"runtime": {"kind": "lodge_m3_resolver"}}, runtime, loaded_ms=0
    )
    canonical.predict(rows)
    assert inference._input(service, rows)[1]["pairs"] == captured.pop()
    with pytest.raises(ValueError, match="identity_evidence"):
        inference._input(
            service,
            [
                {
                    "left_text": "left",
                    "right_text": "right",
                    "identity_evidence": {"invalid": "object"},
                }
            ],
        )


@pytest.mark.parametrize("capacity", ["rows", "bytes"])
def test_claimed_work_over_local_capacity_is_returned_whole_without_forwarding(
    tmp_path, monkeypatch, capacity
):
    import uuid

    service = _service(tmp_path)
    service.max_request_bytes = 1024
    monkeypatch.setattr(
        service, "capability", lambda lock: {"available": True, "unavailable_reason": None}
    )
    monkeypatch.setattr(
        inference, "_run", lambda *args: pytest.fail("over-capacity work must not reach the model")
    )
    rows = (
        [{"text": "first"}, {"text": "second"}]
        if capacity == "rows"
        else [{"text": "full context " * 3000}]
    )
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
    assert delivered[0][2]["outcome"] == "unavailable"
    assert delivered[0][2]["response"] == {"code": "runner_busy"}
    assert delivered[0][2]["input_sha256"] == claim["input_sha256"]
