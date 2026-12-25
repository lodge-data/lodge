"""Explicit loopback services whose complete artifacts match a pinned specification."""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx

from .capacity import listener_pid, serving_gpu_available
from .config import ConfigError


def canonical_hash(value: dict) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _fingerprint(path: Path) -> tuple[int, int, int]:
    value = path.stat()
    return value.st_ino, value.st_size, value.st_mtime_ns


@dataclass
class InferenceService:
    base_url: str
    token: str = field(repr=False)
    identity: dict[str, str]
    specification: dict[str, Any]
    files: dict[Path, tuple[int, int, int]]
    aggregate_sha256: str
    uses_gpu: bool
    model_dir: Path
    runtime_source_dir: Path
    max_request_rows: int
    max_request_bytes: int

    @classmethod
    def load(cls, item: dict, environ: Mapping[str, str]) -> "InferenceService":
        url = urlsplit(str(item.get("url", "")))
        if (
            url.scheme != "http"
            or url.hostname not in {"127.0.0.1", "::1", "localhost"}
            or url.username
            or url.password
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
        ):
            raise ConfigError("inference service URLs must be explicit HTTP loopback origins")
        token = environ.get(str(item.get("token_env", "")), "")
        if not token:
            raise ConfigError("inference service token environment variable is missing")
        max_rows = item.get("max_request_rows", 1)
        max_bytes = item.get("max_request_bytes", 1_048_576)
        if (
            type(max_rows) is not int
            or not 1 <= max_rows <= 100_000
            or type(max_bytes) is not int
            or not 1024 <= max_bytes <= 104_857_600
        ):
            raise ConfigError("inference service row and byte capacity is invalid")
        spec_path = Path(item["specification_file"]).expanduser().resolve(strict=True)
        payload = spec_path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != item.get("specification_sha256"):
            raise ConfigError("inference specification failed independent pin verification")
        spec = json.loads(payload)
        source_root = Path(item["runtime_source_dir"]).expanduser().resolve(strict=True)
        source_digest = hashlib.sha256()
        source_files = {}
        for path in sorted(source_root.rglob("*.py")):
            if not path.is_file():
                continue
            source_relative = path.relative_to(source_root).as_posix().encode()
            source_digest.update(len(source_relative).to_bytes(4, "big"))
            source_digest.update(source_relative)
            source_digest.update(path.read_bytes())
            source_files[path] = _fingerprint(path)
        if not source_files or source_digest.hexdigest() != item.get("runtime_source_sha256"):
            raise ConfigError("inference serving source failed independent pin verification")
        role = spec.get("role")
        kinds = {
            "entity_extractor": "lodge_m1_extractor",
            "entity_encoder": "lodge_m2_encoder",
            "resolution_scorer": "lodge_m3_resolver",
        }
        if role not in kinds:
            raise ConfigError("inference specification uses an unsupported runtime")
        if role == "entity_extractor" and max_rows != 1:
            raise ConfigError("M1 inference services must accept exactly one row per request")
        root = Path(item["model_dir"]).expanduser().resolve(strict=True)
        entries = spec["manifest"]["files"]
        expected = {}
        for entry in entries:
            path = Path(entry["path"])
            if path.is_absolute() or not path.parts or ".." in path.parts:
                raise ConfigError("inference artifact path is unsafe")
            if path.as_posix() in expected:
                raise ConfigError("inference specification repeats an artifact path")
            expected[path.as_posix()] = entry
        if not expected:
            raise ConfigError("inference specification has no artifact files")
        aggregate = hashlib.sha256()
        files = {spec_path: _fingerprint(spec_path), **source_files}
        found = set()
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            relative = path.relative_to(root).as_posix()
            if role == "entity_extractor" and relative not in expected:
                raise ConfigError(f"M1 model directory has an unreviewed artifact: {relative}")
            encoded = relative.encode()
            aggregate.update(len(encoded).to_bytes(4, "big"))
            aggregate.update(encoded)
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                while chunk := stream.read(8 * 1024 * 1024):
                    digest.update(chunk)
                    aggregate.update(chunk)
            if relative in expected:
                entry = expected[relative]
                if (
                    path.stat().st_size != entry["size_bytes"]
                    or digest.hexdigest() != entry["sha256"]
                ):
                    raise ConfigError(f"inference artifact failed verification: {relative}")
                found.add(relative)
            files[path] = _fingerprint(path)
        if found != set(expected):
            raise ConfigError("inference specification names missing artifact files")
        return cls(
            base_url=str(item["url"]).rstrip("/"),
            token=token,
            identity={
                "runtime_kind": kinds[role],
                "artifact_sha256": spec["artifact_sha256"],
                "runtime_identity_sha256": spec["runtime_identity_sha256"],
                "manifest_sha256": canonical_hash(spec["manifest"]),
                "environment_sha256": canonical_hash(spec["environment_lock"]),
            },
            specification=spec,
            files=files,
            aggregate_sha256=aggregate.hexdigest(),
            uses_gpu=role in {"entity_extractor", "resolution_scorer"},
            model_dir=root,
            runtime_source_dir=source_root,
            max_request_rows=max_rows,
            max_request_bytes=max_bytes,
        )

    def _process_matches(self) -> bool:
        pid = listener_pid(self.base_url)
        if pid is None:
            raise ConnectionRefusedError("Configured local service is not listening")
        args = Path(f"/proc/{pid}/cmdline").read_bytes().decode().strip("\0").split("\0")

        def argument(name: str, default="") -> str:
            for index, value in enumerate(args):
                if value.startswith(name + "="):
                    return value.split("=", 1)[1]
                if value == name and index + 1 < len(args):
                    return args[index + 1]
            return default

        directory = argument("--model-dir")
        module = {
            "lodge_m1_extractor": "training.extractor.serving.server",
            "lodge_m2_encoder": "training.m2.serving.server",
            "lodge_m3_resolver": "training.m3.serving.server",
        }[self.identity["runtime_kind"]]
        if not (
            directory
            and argument("-m") == module
            and Path(f"/proc/{pid}/cwd").resolve() == self.runtime_source_dir
            and Path(directory).resolve() == self.model_dir
            and (self.uses_gpu or argument("--device", "cuda") == "cpu")
        ):
            return False
        python = (
            subprocess.run(
                [str(Path(f"/proc/{pid}/exe")), "--version"],
                capture_output=True,
                text=True,
                check=True,
                timeout=2,
            )
            .stdout.strip()
            .removeprefix("Python ")
        )
        expected = str(self.specification["environment_lock"]["python"])
        return python == expected or python.startswith(expected + ".")

    def _startup_environment_value(self, name: str) -> str | None:
        pid = listener_pid(self.base_url)
        if pid is None:
            return None
        prefix = name.encode() + b"="
        for entry in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
            if entry.startswith(prefix):
                return entry[len(prefix) :].decode()
        return None

    def _environment_matches(self, meta: dict) -> bool:
        versions = meta.get("runtime_versions", {})
        device = meta.get("device", {})
        if not isinstance(versions, dict) or not isinstance(device, dict):
            return False
        sampler = None
        if "VLLM_USE_FLASHINFER_SAMPLER" in self.specification["environment_lock"]:
            sampler = (
                "0"
                if meta.get("legacy_blackwell_sampler_workaround") is True
                else self._startup_environment_value("VLLM_USE_FLASHINFER_SAMPLER")
            )
        values = {
            "torch": versions.get("torch"),
            "transformers": versions.get("transformers"),
            "peft": versions.get("peft"),
            "sentence_transformers": versions.get("sentence-transformers"),
            "runtime": "vllm==" + str(versions.get("vllm")),
            "embedding_dimension": meta.get("dimension"),
            "max_length": meta.get("max_length"),
            "served_model_id": meta.get("model_id"),
            "render_version": meta.get("render_version"),
            "prompt_version": meta.get("prompt_version"),
            "cuda_runtime": device.get("cuda_runtime"),
            "VLLM_USE_FLASHINFER_SAMPLER": sampler,
        }
        return all(
            key in values and values[key] == value
            for key, value in self.specification["environment_lock"].items()
            if key != "python"  # Checked against the actual listener interpreter above.
        )

    def capability(self, gpu_lock_file: Path | None = None) -> dict:
        result = {
            "identity": self.identity,
            "available": False,
            "unavailable_reason": "offline",
            "max_request_rows": self.max_request_rows,
            "max_request_bytes": self.max_request_bytes,
        }
        try:
            pinned_source = {
                path
                for path in self.files
                if path.suffix == ".py" and path.is_relative_to(self.runtime_source_dir)
            }
            if set(self.runtime_source_dir.rglob("*.py")) != pinned_source:
                return {**result, "unavailable_reason": "identity_invalid"}
            if self.identity["runtime_kind"] == "lodge_m1_extractor":
                pinned_model = {path for path in self.files if path.is_relative_to(self.model_dir)}
                actual_model = {path for path in self.model_dir.rglob("*") if path.is_file()}
                if pinned_model != actual_model:
                    return {**result, "unavailable_reason": "identity_invalid"}
            if any(_fingerprint(path) != stamp for path, stamp in self.files.items()):
                return {**result, "unavailable_reason": "identity_invalid"}
            if not self._process_matches():
                return {**result, "unavailable_reason": "identity_invalid"}
            m2 = self.identity["runtime_kind"] == "lodge_m2_encoder"
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=2) as client:
                response = client.get(
                    self.base_url + ("/v1/models" if m2 else "/meta"),
                    headers={"Authorization": "Bearer " + self.token},
                )
            if response.status_code != 200:
                return {**result, "unavailable_reason": "identity_invalid"}
            metadata = response.json()
            if not isinstance(metadata, dict):
                return {**result, "unavailable_reason": "identity_invalid"}
            if m2:
                meta = metadata.get("metadata", {}).get("encoder_runtime", {})
                valid = (
                    meta.get("artifact_sha256") == self.aggregate_sha256
                    and meta.get("runtime") == "sentence_transformers_direct_torch"
                    and any(
                        item.get("id") == self.specification["served_model_id"]
                        for item in metadata.get("data", [])
                    )
                    and meta.get("dimension")
                    == self.specification["manifest"]["embedding_dimension"]
                    and meta.get("max_length")
                    == self.specification["manifest"]["maximum_sequence_length"]
                )
            elif self.identity["runtime_kind"] == "lodge_m1_extractor":
                meta = metadata
                manifest = self.specification["manifest"]
                valid = (
                    meta.get("model_meta_sha256") == self.identity["runtime_identity_sha256"]
                    and meta.get("artifact_sha256") == self.aggregate_sha256
                    and meta.get("model_id") == self.specification["served_model_id"]
                    and meta.get("prompt_version") == manifest["prompt_version"]
                    and meta.get("max_length")
                    == self.specification["environment_lock"]["max_length"]
                )
            else:
                meta = metadata
                manifest = self.specification["manifest"]
                valid = (
                    meta.get("model_meta_sha256") == self.identity["runtime_identity_sha256"]
                    and meta.get("model_id") == self.specification["served_model_id"]
                    and meta.get("render_version") == manifest["render_version"]
                    and meta.get("prompt_contract") == manifest["prompt_contract"]
                    and meta.get("max_length")
                    == self.specification["environment_lock"]["max_length"]
                    and meta.get("oversize_policy") == "lossless_anchored_windows_v1"
                )
            if not valid or not self._environment_matches(meta):
                return {**result, "unavailable_reason": "identity_invalid"}
            if self.uses_gpu and not serving_gpu_available(self.base_url, gpu_lock_file):
                return {**result, "unavailable_reason": "busy"}
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=2) as client:
                metrics = client.get(
                    self.base_url + "/metrics",
                    headers={"Authorization": "Bearer " + self.token},
                )
            if metrics.status_code in {401, 403}:
                return {**result, "unavailable_reason": "identity_invalid"}
            metric = {
                "lodge_m1_extractor": "lodge_m1_active_requests",
                "lodge_m2_encoder": "lodge_m2_active_requests",
                "lodge_m3_resolver": "lodge_m3_active_requests",
            }[self.identity["runtime_kind"]]
            active = next(
                (
                    line.split()[-1]
                    for line in metrics.text.splitlines()
                    if line.startswith(metric + " ")
                ),
                None,
            )
            if metrics.status_code != 200 or active is None:
                return result
            try:
                active_count = float(active)
            except ValueError:
                return result
            if not math.isfinite(active_count) or active_count < 0:
                return result
            if active_count > 0:
                return {**result, "unavailable_reason": "busy"}
            return {
                **result,
                "available": valid,
                "unavailable_reason": None if valid else "identity_invalid",
            }
        except (OSError, httpx.TransportError, subprocess.SubprocessError):
            return result
        except (ValueError, KeyError, TypeError, AttributeError):
            return {**result, "unavailable_reason": "identity_invalid"}


def load_inference_services(
    path: Path | None, environ: Mapping[str, str]
) -> list[InferenceService]:
    if path is None:
        return []
    try:
        config = json.loads(path.read_bytes())
        services = [InferenceService.load(item, environ) for item in config["services"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ConfigError(
            "inference service configuration or pinned artifacts are invalid"
        ) from exc
    identities = [canonical_hash(service.identity) for service in services]
    if len(services) > 16 or len(identities) != len(set(identities)):
        raise ConfigError("inference services must name at most16 unique model identities")
    return services
