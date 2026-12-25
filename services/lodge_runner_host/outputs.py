"""Collect what an entrypoint wrote and upload it, for each kind of run."""

from __future__ import annotations

import hashlib
import json
import math
import os
import stat
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from .claim import (
    METRICS_FILENAME,
    PREDICTIONS_FILENAME,
    Lease,
    RunManifest,
    build_evaluation_result,
    build_result_manifest,
    build_training_result,
)
from .client import LodgeClient
from .download import sha256_file
from .errors import LodgeRequestError, LodgeUnavailable
from .logs import get_logger

log = get_logger(__name__)

BUNDLE_FILENAMES = ("model-bundle.zip", "model-bundle.tar.gz")
RUN_LOG_FILENAME = "run.log"
MAX_METRICS_BYTES = 1024 * 1024
MAX_METRICS = 500
MAX_BUNDLE_PARTS = 256
#: The most of a run's console output Lodge keeps; the runner host's own log holds all of it.
MAX_LOG_BYTES = 1024 * 1024


class OutputError(Exception):
    """The entrypoint's output is missing or unusable; the message is the run's failure."""


def _regular_file(path: Path, what: str) -> os.stat_result:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise OutputError(f"entrypoint exited with code 0 but did not write {what}") from None
    if not stat.S_ISREG(info.st_mode):
        raise OutputError(f"{what} must be a regular file, not a link or directory")
    return info


def read_metrics(path: Path) -> dict[str, Any]:
    """The metrics an entrypoint wrote: a non-empty JSON object of finite numbers."""
    info = _regular_file(path, METRICS_FILENAME)
    if info.st_size > MAX_METRICS_BYTES:
        raise OutputError(f"{METRICS_FILENAME} is larger than {MAX_METRICS_BYTES} bytes")
    try:
        metrics = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OutputError(f"{METRICS_FILENAME} is not valid JSON: {exc}") from exc
    if not isinstance(metrics, dict) or not metrics or len(metrics) > MAX_METRICS:
        raise OutputError(f"{METRICS_FILENAME} must be a JSON object of 1 to {MAX_METRICS} metrics")
    for name, value in metrics.items():
        if (
            not name
            or len(name) > 128
            or isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise OutputError(f"metric {name!r} must be a finite number")
    return metrics


class OutputUploader:
    def __init__(self, client: LodgeClient, lease: Lease) -> None:
        self._client = client
        self._lease = lease

    def _upload(self, name: str, path: Path, size: int) -> dict[str, Any]:
        try:
            return self._client.upload_output(
                self._lease.run_id, self._lease.lease_token, name, path, size
            )
        except LodgeRequestError as exc:
            if exc.status_code == 413:
                raise OutputError(f"Lodge rejected {name} ({size} bytes) as too large") from exc
            raise OutputError(f"upload of {name} was rejected: {exc}") from exc
        except LodgeUnavailable as exc:
            raise OutputError(f"upload of {name} failed: {exc}") from exc

    def _upload_verified(self, name: str, path: Path, size: int, sha256: str) -> None:
        receipt = self._upload(name, path, size)
        if receipt.get("sha256") != sha256 or receipt.get("size_bytes") != size:
            raise OutputError(
                f"uploaded {name} does not match the local file: local sha256 {sha256} "
                f"({size} bytes), Lodge received {receipt.get('sha256')} "
                f"({receipt.get('size_bytes')} bytes)"
            )

    def predictions(self, manifest: RunManifest, out_dir: Path) -> dict[str, Any]:
        path = out_dir / PREDICTIONS_FILENAME
        info = _regular_file(path, PREDICTIONS_FILENAME)
        try:
            with path.open("rb") as handle:
                parquet = pq.ParquetFile(handle)
                row_count = parquet.metadata.num_rows
                columns = list(parquet.schema_arrow.names)
        except Exception as exc:
            raise OutputError(f"{PREDICTIONS_FILENAME} is not a valid parquet file: {exc}") from exc
        sha256 = sha256_file(path)
        log.info(
            "run %s: uploading %s (%d bytes, %d rows)",
            self._lease.run_id,
            path.name,
            info.st_size,
            row_count,
        )
        self._upload_verified(PREDICTIONS_FILENAME, path, info.st_size, sha256)
        return build_result_manifest(manifest, sha256, info.st_size, row_count, columns)

    def evaluation(self, manifest: RunManifest, out_dir: Path) -> dict[str, Any]:
        result = build_evaluation_result(manifest, read_metrics(out_dir / METRICS_FILENAME))
        mapping = out_dir / "evaluation.json"
        predictions = out_dir / PREDICTIONS_FILENAME
        if os.path.lexists(mapping) or os.path.lexists(predictions):
            info = _regular_file(mapping, "evaluation.json")
            if info.st_size > MAX_METRICS_BYTES:
                raise OutputError("evaluation.json is larger than 1 MiB")
            try:
                evaluation = json.loads(mapping.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise OutputError(f"evaluation.json is not valid JSON: {exc}") from exc
            if not isinstance(evaluation, dict):
                raise OutputError("evaluation.json must be a JSON object")
            result["predictions"] = self.predictions(manifest, out_dir)["predictions"]
            result["evaluation"] = evaluation
        return result

    def training(self, manifest: RunManifest, out_dir: Path, part_bytes: int) -> dict[str, Any]:
        found = [name for name in BUNDLE_FILENAMES if os.path.lexists(out_dir / name)]
        if len(found) != 1:
            raise OutputError(
                "entrypoint exited with code 0 but did not write exactly one of "
                + " or ".join(BUNDLE_FILENAMES)
            )
        name = found[0]
        path = out_dir / name
        info = _regular_file(path, name)
        if info.st_size == 0:
            raise OutputError(f"{name} is empty")
        count = -(-info.st_size // part_bytes)
        if count > MAX_BUNDLE_PARTS:
            raise OutputError(
                f"{name} is {info.st_size} bytes, more than {MAX_BUNDLE_PARTS} parts of "
                f"{part_bytes} bytes"
            )
        metrics_path = out_dir / METRICS_FILENAME
        metrics = read_metrics(metrics_path) if os.path.lexists(metrics_path) else None
        sha256, parts = self._upload_parts(path, name, part_bytes, out_dir)
        bundle = {
            "filename": name,
            "sha256": sha256,
            "size_bytes": info.st_size,
            "parts": parts,
        }
        return build_training_result(manifest, bundle, metrics)

    def _upload_parts(
        self, path: Path, name: str, part_bytes: int, scratch: Path
    ) -> tuple[str, list[dict[str, Any]]]:
        """Upload ``path`` in order as parts; returns the whole file's SHA-256 and the parts."""
        parts: list[dict[str, Any]] = []
        whole = hashlib.sha256()
        part_path = scratch / f".{name}.part"
        with path.open("rb") as source:
            index = 0
            while chunk := source.read(part_bytes):
                whole.update(chunk)
                part_path.write_bytes(chunk)
                part_name = f"{name}.part{index:04d}"
                part_sha = hashlib.sha256(chunk).hexdigest()
                log.info(
                    "run %s: uploading %s (%d bytes)", self._lease.run_id, part_name, len(chunk)
                )
                self._upload_verified(part_name, part_path, len(chunk), part_sha)
                parts.append({"filename": part_name, "sha256": part_sha, "size_bytes": len(chunk)})
                index += 1
        part_path.unlink(missing_ok=True)
        return whole.hexdigest(), parts

    def run_log(self, log_path: Path) -> None:
        """Send the end of the entrypoint's console output; a failure here never fails the run."""
        try:
            info = os.lstat(log_path)
        except FileNotFoundError:
            return
        if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
            return
        path = log_path
        if info.st_size > MAX_LOG_BYTES:
            path = log_path.with_name(log_path.name + ".tail")
            note = (
                f"[log truncated: showing the last {MAX_LOG_BYTES} of {info.st_size} bytes; "
                "the runner host's own log holds all of it]\n"
            ).encode()
            with log_path.open("rb") as source, path.open("wb") as sink:
                source.seek(info.st_size - MAX_LOG_BYTES)
                source.readline()  # start on a line boundary
                sink.write(note)
                sink.write(source.read())
        try:
            self._upload(RUN_LOG_FILENAME, path, path.stat().st_size)
        except Exception as exc:  # noqa: BLE001 - the log is best effort
            log.warning("run %s: could not upload the run log: %s", self._lease.run_id, exc)


__all__ = ["OutputError", "OutputUploader", "read_metrics"]
