"""Hash-verified Lodge M2/M3 runtime behind the governed inference contract."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

from lodge_model_serving.manifest import (
    ServingConfigurationError,
    download_verified_blob,
    manifest_from_environment,
)


def download_bundle(manifest: dict[str, Any]) -> Path:
    entries = manifest.get("artifacts")
    if not isinstance(entries, list) or not entries:
        raise ServingConfigurationError("Managed serving manifest omits artifact files")
    root = Path(mkdtemp(prefix="lodge-managed-model-"))
    identity = os.environ.get("AZURE_CLIENT_ID") or None
    try:
        for entry in entries:
            if not isinstance(entry, dict):
                raise ServingConfigurationError("Managed serving artifact entry is invalid")
            relative = Path(str(entry.get("path") or ""))
            if relative.is_absolute() or not relative.parts or ".." in relative.parts:
                raise ServingConfigurationError("Managed serving artifact path is unsafe")
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            download_verified_blob(
                str(entry.get("url") or ""),
                target,
                managed_identity_client_id=identity,
                expected_size=int(entry.get("size_bytes") or 0),
                expected_sha256=str(entry.get("sha256") or ""),
            )
    except BaseException:
        shutil.rmtree(root)
        raise
    return root


class ManagedModelRuntime:
    def __init__(self, manifest: dict[str, Any], runtime: Any, *, loaded_ms: float) -> None:
        self.manifest = manifest
        self.runtime = runtime
        self.loaded_ms = loaded_ms
        self.first_request = True

    @classmethod
    def load(cls) -> "ManagedModelRuntime":
        started = time.perf_counter()
        _payload, manifest = manifest_from_environment()
        runtime_config = manifest.get("runtime")
        if not isinstance(runtime_config, dict):
            raise ServingConfigurationError("Managed serving manifest omits runtime identity")
        model_dir = download_bundle(manifest)
        kind = runtime_config.get("kind")
        environment = manifest.get("environment")
        if not isinstance(environment, dict):
            raise ServingConfigurationError("Managed serving environment is invalid")
        runtime: Any
        if kind == "lodge_m2_encoder":
            from training.m2.serving.runtime import EncoderRuntime

            runtime = EncoderRuntime(
                model_dir=str(model_dir),
                model_name=str(environment.get("served_model_id") or "encoder-v2"),
                device="cpu",
                dimension=int(environment.get("embedding_dimension") or 1024),
                batch_size=int(os.environ.get("LODGE_MODEL_BATCH_SIZE", "16")),
            )
        elif kind == "lodge_m3_resolver":
            from training.m3.serving.server import M3ScoringRuntime

            max_length = int(environment.get("max_length") or 8192)
            runtime = M3ScoringRuntime(
                model_dir=model_dir,
                batch_size=int(os.environ.get("LODGE_MODEL_BATCH_SIZE", "32")),
                fallback_batch_size=4,
                max_num_batched_tokens=int(environment.get("max_num_batched_tokens") or max_length),
                max_length=max_length,
                gpu_memory_utilization=0.9,
                enable_prefix_caching=True,
                dtype=os.environ.get("LODGE_MODEL_DTYPE", "float16"),
                enforce_eager=True,
            )
        else:
            raise ServingConfigurationError(f"Unsupported managed runtime: {kind}")
        return cls(manifest, runtime, loaded_ms=(time.perf_counter() - started) * 1000)

    def predict(
        self, rows: list[dict[str, Any]], *, capture: dict[str, Any] | None = None
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        started = time.perf_counter()
        kind = self.manifest["runtime"]["kind"]
        if capture is not None and kind != "lodge_m3_resolver":
            raise ValueError("Qualification capture requires the M3 runtime")
        if kind == "lodge_m2_encoder":
            texts = [str(row.get("text") or "") for row in rows]
            if any(not text for text in texts):
                raise ValueError("Every M2 inference row requires non-empty text")
            predictions = [{"embedding": vector} for vector in self.runtime.embed(texts)]
        else:
            pairs = []
            for row in rows:
                if set(row) - {"left_text", "right_text", "identity_evidence"}:
                    raise ValueError("M3 inference rows contain unsupported fields")
                left = row.get("left_text")
                right = row.get("right_text")
                if not isinstance(left, str) or not left or not isinstance(right, str) or not right:
                    raise ValueError("Every M3 inference row requires left_text and right_text")
                pair = [left, right]
                evidence = row.get("identity_evidence")
                if evidence is not None:
                    if not isinstance(evidence, str):
                        raise ValueError("M3 identity_evidence must be text")
                    pair.append(evidence)
                pairs.append(pair)
            predictions = (
                self.runtime.score(pairs)
                if capture is None
                else self.runtime.score(pairs, capture=capture)
            )
        cold_start = self.first_request
        self.first_request = False
        return predictions, {
            "row_count": len(predictions),
            "inference_ms": (time.perf_counter() - started) * 1000,
            "model_load_ms": self.loaded_ms if cold_start else 0.0,
            "cold_start": cold_start,
            **(
                {"governed_pair_schema": "identity_evidence_v1"}
                if kind == "lodge_m3_resolver"
                else {}
            ),
        }
