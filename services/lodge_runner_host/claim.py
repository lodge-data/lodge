"""Parse and validate claim responses; build the local and result manifests."""

from __future__ import annotations

import copy
import json
import math
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .archive import ARCHIVE_FORMATS
from .errors import PreparationError, ProtocolError

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_FILENAME_CHARS = 128
INPUT_KINDS = ("video", "datatable")
PREDICTIONS_FILENAME = "predictions.parquet"
METRICS_FILENAME = "metrics.json"
RUN_KINDS = ("batch_predict", "evaluate", "train")
#: The input a run of each kind must be given; every other declared input is optional.
REQUIRED_ROLE = {"batch_predict": "prediction", "evaluate": "evaluation", "train": "train"}
#: The output a run of each kind must declare in its manifest.
REQUIRED_OUTPUT = {
    "batch_predict": ("predictions", "parquet"),
    "evaluate": ("metrics", "json"),
    "train": ("bundle", "archive"),
}


@dataclass(frozen=True)
class Lease:
    run_id: str
    lease_token: str = field(repr=False)
    heartbeat_interval_seconds: float


@dataclass(frozen=True)
class RunInput:
    index: int
    role: str
    kind: str
    url: str
    size_bytes: int
    sha256: str | None
    filename: str | None


@dataclass(frozen=True)
class Overlay:
    """The draft source laid over the extracted bundle before the run starts."""

    url: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class RunManifest:
    raw: dict[str, Any]
    run_id: str
    run_kind: str
    model_id: str
    runner_label: str
    artifact_url: str
    artifact_format: str
    artifact_size_bytes: int
    #: The bundle's expanded size, when Lodge reports it; None for older manifests.
    artifact_extracted_bytes: int | None
    artifact_sha256: str
    max_runtime_seconds: float
    inputs: tuple[RunInput, ...]
    overlay: Overlay | None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def parse_lease(body: dict[str, Any]) -> Lease:
    """Read the fields needed to heartbeat and complete; ProtocolError if unusable."""
    run_id = body.get("run_id")
    try:
        run_id = str(uuid.UUID(str(run_id)))
    except ValueError as exc:
        raise ProtocolError("claim response has an invalid run_id") from exc
    lease_token = body.get("lease_token")
    if not isinstance(lease_token, str) or not lease_token:
        raise ProtocolError("claim response has no lease_token")
    interval = body.get("heartbeat_interval_seconds")
    if not _is_number(interval) or interval <= 0:
        raise ProtocolError("claim response has an invalid heartbeat_interval_seconds")
    return Lease(run_id=run_id, lease_token=lease_token, heartbeat_interval_seconds=float(interval))


def _require_str(container: dict[str, Any], key: str, where: str) -> str:
    value = container.get(key)
    if not isinstance(value, str) or not value:
        raise PreparationError(f"invalid run manifest: {where}.{key} must be a non-empty string")
    return value


def _require_size(container: dict[str, Any], key: str, where: str) -> int:
    value = container.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise PreparationError(
            f"invalid run manifest: {where}.{key} must be a non-negative integer"
        )
    return value


def _optional_sha256(container: dict[str, Any], key: str, where: str) -> str | None:
    value = container.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not _SHA256_RE.fullmatch(value.lower()):
        raise PreparationError(f"invalid run manifest: {where}.{key} must be 64 hex characters")
    return value.lower()


def _parse_input(index: int, item: Any) -> RunInput:
    where = f"inputs[{index}]"
    if not isinstance(item, dict):
        raise PreparationError(f"invalid run manifest: {where} must be an object")
    kind = _require_str(item, "kind", where)
    if kind not in INPUT_KINDS:
        raise PreparationError(f"invalid run manifest: {where}.kind {kind!r} is not supported")
    filename = item.get("filename")
    return RunInput(
        index=index,
        role=_require_str(item, "role", where),
        kind=kind,
        url=_require_str(item, "url", where),
        size_bytes=_require_size(item, "size_bytes", where),
        sha256=_optional_sha256(item, "sha256", where),
        filename=filename if isinstance(filename, str) and filename else None,
    )


def _parse_overlay(item: Any) -> Overlay | None:
    if item is None:
        return None
    if not isinstance(item, dict):
        raise PreparationError("invalid run manifest: source_overlay must be an object")
    sha256 = _optional_sha256(item, "sha256", "source_overlay")
    if sha256 is None:
        raise PreparationError("invalid run manifest: source_overlay.sha256 is required")
    return Overlay(
        url=_require_str(item, "url", "source_overlay"),
        size_bytes=_require_size(item, "size_bytes", "source_overlay"),
        sha256=sha256,
    )


def parse_run_manifest(body: dict[str, Any], lease: Lease) -> RunManifest:
    """Validate the claim manifest; PreparationError explains any problem."""
    manifest = body.get("manifest")
    if not isinstance(manifest, dict):
        raise PreparationError("invalid run manifest: manifest must be an object")
    if manifest.get("schema_version") != 1 or isinstance(manifest.get("schema_version"), bool):
        raise PreparationError("invalid run manifest: unsupported schema_version")
    if manifest.get("run_id") != lease.run_id:
        raise PreparationError("invalid run manifest: manifest.run_id does not match the claim")
    version = manifest.get("model_version")
    if not isinstance(version, dict):
        raise PreparationError("invalid run manifest: model_version must be an object")
    artifact_format = _require_str(version, "artifact_format", "model_version")
    if artifact_format not in ARCHIVE_FORMATS:
        raise PreparationError(
            f"invalid run manifest: unsupported artifact_format {artifact_format!r}"
        )
    artifact_sha256 = _optional_sha256(version, "artifact_sha256", "model_version")
    if artifact_sha256 is None:
        raise PreparationError("invalid run manifest: model_version.artifact_sha256 is required")
    max_runtime = manifest.get("max_runtime_seconds")
    if not _is_number(max_runtime) or max_runtime <= 0:
        raise PreparationError("invalid run manifest: max_runtime_seconds must be positive")
    run_kind = _require_str(manifest, "run_kind", "manifest")
    if run_kind not in RUN_KINDS:
        raise PreparationError(f"invalid run manifest: unsupported run_kind {run_kind!r}")
    outputs = manifest.get("outputs")
    name, expected = REQUIRED_OUTPUT[run_kind]
    declared = outputs.get(name) if isinstance(outputs, dict) else None
    if not isinstance(declared, dict) or declared.get("format") != expected:
        raise PreparationError(f"invalid run manifest: outputs.{name}.format must be {expected}")
    overlay = _parse_overlay(manifest.get("source_overlay"))
    raw_inputs = manifest.get("inputs")
    if not isinstance(raw_inputs, list):
        raise PreparationError("invalid run manifest: inputs must be a list")
    inputs = tuple(_parse_input(index, item) for index, item in enumerate(raw_inputs))
    roles = [item.role for item in inputs]
    if len(set(roles)) != len(roles):
        raise PreparationError("invalid run manifest: input roles must be unique")
    return RunManifest(
        raw=manifest,
        run_id=lease.run_id,
        run_kind=run_kind,
        model_id=_require_str(manifest, "model_id", "manifest"),
        runner_label=_require_str(manifest, "runner_label", "manifest"),
        artifact_url=_require_str(version, "artifact_url", "model_version"),
        artifact_format=artifact_format,
        artifact_size_bytes=_require_size(version, "artifact_size_bytes", "model_version"),
        artifact_extracted_bytes=(
            None
            if version.get("artifact_extracted_bytes") is None
            else _require_size(version, "artifact_extracted_bytes", "model_version")
        ),
        artifact_sha256=artifact_sha256,
        max_runtime_seconds=float(max_runtime),
        inputs=inputs,
        overlay=overlay,
    )


def check_inputs_match_spec(manifest: RunManifest, spec_inputs: dict[str, str]) -> None:
    """Lodge must supply the input this kind of run needs and nothing the bundle does not declare.

    Every other declared input (the context table) is optional: a run may omit it.
    """
    supplied = {item.role: item.kind for item in manifest.inputs}
    required = REQUIRED_ROLE[manifest.run_kind]
    missing = sorted({required} & set(spec_inputs) - set(supplied))
    if missing:
        raise PreparationError(
            f"Lodge did not supply input role(s) {missing} that lodge-model.json declares"
        )
    if required not in supplied:
        raise PreparationError(
            f"a {manifest.run_kind} run needs a {required!r} input, and Lodge supplied none"
        )
    undeclared = sorted(set(supplied) - set(spec_inputs))
    if undeclared:
        raise PreparationError(
            f"Lodge supplied input role(s) {undeclared} that lodge-model.json does not declare"
        )
    for role, kind in spec_inputs.items():
        if role in supplied and supplied[role] != kind:
            raise PreparationError(
                f"input role {role!r} is a {supplied[role]} but lodge-model.json expects {kind}"
            )


def local_input_name(item: RunInput) -> str:
    """A filesystem-safe local name that keeps the original extension when possible."""
    base = _SAFE_FILENAME_RE.sub("_", item.filename or item.role).lstrip(".")
    base = base[-_MAX_FILENAME_CHARS:] or "input"
    return f"{item.index:03d}-{base}"


def write_local_manifest(
    manifest: RunManifest,
    bundle_dir: Path,
    input_paths: dict[int, Path],
    out_dir: Path,
    path: Path,
) -> None:
    """Write the claim manifest plus local paths for the entrypoint (owner-only)."""
    local = copy.deepcopy(manifest.raw)
    local["model_version"]["path"] = str(bundle_dir)
    for index, item in enumerate(local["inputs"]):
        item["path"] = str(input_paths[index])
    local["output_dir"] = str(out_dir)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(local, handle, indent=2, sort_keys=True)


def _result(manifest: RunManifest, **fields: Any) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "status": "succeeded",
        "run_id": manifest.run_id,
        "model_id": manifest.model_id,
        "run_kind": manifest.run_kind,
        **fields,
    }


def build_result_manifest(
    manifest: RunManifest, sha256: str, size_bytes: int, row_count: int, columns: list[str]
) -> dict[str, Any]:
    return _result(
        manifest,
        predictions={
            "filename": PREDICTIONS_FILENAME,
            "sha256": sha256,
            "size_bytes": size_bytes,
            "row_count": row_count,
            "columns": columns,
        },
    )


def build_evaluation_result(manifest: RunManifest, metrics: dict[str, Any]) -> dict[str, Any]:
    return _result(manifest, metrics=metrics)


def build_training_result(
    manifest: RunManifest, bundle: dict[str, Any], metrics: dict[str, Any] | None
) -> dict[str, Any]:
    fields: dict[str, Any] = {"bundle": bundle}
    if metrics is not None:
        fields["metrics"] = metrics
    return _result(manifest, **fields)
