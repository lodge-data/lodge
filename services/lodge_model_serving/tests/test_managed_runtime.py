from __future__ import annotations

import hashlib
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from lodge_model_serving.managed_runtime import ManagedModelRuntime, download_bundle
from lodge_model_serving.manifest import ServingConfigurationError


def test_managed_app_import_does_not_require_generic_tabular_frameworks() -> None:
    script = """
import builtins
real_import = builtins.__import__
def guarded_import(name, *args, **kwargs):
    if name.split('.')[0] in {'joblib', 'pandas', 'sklearn'}:
        raise RuntimeError(f'unexpected generic runtime import: {name}')
    return real_import(name, *args, **kwargs)
builtins.__import__ = guarded_import
import lodge_model_serving.managed_app
"""

    completed = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )

    assert completed.returncode == 0, completed.stderr


def test_managed_bundle_verifies_every_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = b"verified weights"

    def download(_url, target, **kwargs):
        assert kwargs["expected_size"] == len(payload)
        assert kwargs["expected_sha256"] == hashlib.sha256(payload).hexdigest()
        target.write_bytes(payload)

    monkeypatch.setattr(
        "lodge_model_serving.managed_runtime.download_verified_blob",
        download,
    )
    manifest = {
        "artifacts": [
            {
                "path": "weights/model.safetensors",
                "url": "https://account.blob.core.windows.net/models/model.safetensors",
                "size_bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        ]
    }

    root = download_bundle(manifest)

    assert (root / "weights/model.safetensors").read_bytes() == payload


def test_managed_bundle_rejects_path_traversal() -> None:
    with pytest.raises(ServingConfigurationError, match="unsafe"):
        download_bundle(
            {
                "artifacts": [
                    {
                        "path": "../weights.bin",
                        "url": "https://account.blob.core.windows.net/models/weights.bin",
                        "size_bytes": 1,
                        "sha256": "0" * 64,
                    }
                ]
            }
        )


def test_m2_prediction_contract_preserves_embeddings() -> None:
    runtime = ManagedModelRuntime(
        {
            "runtime": {"kind": "lodge_m2_encoder"},
            "model_version_id": "00000000-0000-4000-8000-000000000001",
        },
        SimpleNamespace(embed=lambda texts: [[float(len(text))] for text in texts]),
        loaded_ms=12.0,
    )

    predictions, telemetry = runtime.predict([{"text": "Lodge"}])

    assert predictions == [{"embedding": [5.0]}]
    assert telemetry["cold_start"] is True
    assert telemetry["model_load_ms"] == 12.0


@pytest.mark.parametrize(
    ("environment", "expected_tokens"),
    [
        ({"max_length": 8192}, 8192),
        ({"max_length": 40960}, 40960),
        ({"max_length": 8192, "max_num_batched_tokens": 16384}, 16384),
    ],
)
def test_managed_m3_preserves_context_with_bounded_profile_and_t4_compatible_fp16(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, environment: dict, expected_tokens: int
) -> None:
    captured: dict[str, object] = {}
    monkeypatch.delenv("LODGE_MODEL_DTYPE", raising=False)

    class FakeM3ScoringRuntime:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

    monkeypatch.setitem(
        sys.modules,
        "training.m3.serving.server",
        types.SimpleNamespace(M3ScoringRuntime=FakeM3ScoringRuntime),
    )
    monkeypatch.setattr(
        "lodge_model_serving.managed_runtime.manifest_from_environment",
        lambda: (
            {},
            {
                "runtime": {"kind": "lodge_m3_resolver"},
                "environment": environment,
            },
        ),
    )
    monkeypatch.setattr(
        "lodge_model_serving.managed_runtime.download_bundle", lambda _manifest: tmp_path
    )

    ManagedModelRuntime.load()

    assert captured["dtype"] == "float16"
    assert captured["enforce_eager"] is True
    assert captured["max_length"] == environment["max_length"]
    assert captured["max_num_batched_tokens"] == expected_tokens


def test_m3_governed_prediction_preserves_full_identity_evidence() -> None:
    captured = []
    runtime = ManagedModelRuntime(
        {"runtime": {"kind": "lodge_m3_resolver"}},
        SimpleNamespace(
            score=lambda pairs: (
                captured.extend(pairs) or [{"outcome": "distinct", "confidence": 1.0}]
            )
        ),
        loaded_ms=1.0,
    )
    evidence = "complete identifying evidence " * 1000
    predictions, telemetry = runtime.predict(
        [{"left_text": "Left", "right_text": "Right", "identity_evidence": evidence}]
    )
    assert captured == [["Left", "Right", evidence]]
    assert predictions == [{"outcome": "distinct", "confidence": 1.0}]
    assert telemetry["row_count"] == 1
    with pytest.raises(ValueError, match="identity_evidence must be text"):
        runtime.predict(
            [{"left_text": "Left", "right_text": "Right", "identity_evidence": {"bad": True}}]
        )
    with pytest.raises(ValueError, match="unsupported fields"):
        runtime.predict([{"left_text": "Left", "right_text": "Right", "extra": "data"}])
    with pytest.raises(ValueError, match="requires left_text and right_text"):
        runtime.predict([{"left_text": 123, "right_text": "Right"}])


def test_managed_metadata_advertises_governed_pair_evidence_support() -> None:
    import asyncio

    from lodge_model_serving.managed_app import metadata

    runtime = SimpleNamespace(
        manifest={"runtime": {"kind": "lodge_m3_resolver"}},
        runtime=SimpleNamespace(public_meta=lambda: {"model_id": "test-m3"}),
    )
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(runtime=runtime)))
    result = asyncio.run(metadata(request))
    assert result == {"model_id": "test-m3", "governed_pair_schema": "identity_evidence_v1"}
