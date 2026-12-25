"""A fake Lodge server on httpx.MockTransport plus bundle builders for the tests."""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tarfile
import threading
import uuid
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx

from lodge_runner_host.config import HostConfig, RetryPolicy

BASE_URL = "https://lodge.test"
TOKEN = "lmr_" + "ab" * 24
LABEL = "gpu-a100"
BUNDLE_URL = "/api/objects/v2bundlecapabilitysecret"
VIDEO_URL = "/api/media/m1videocapabilitysecret"
TABLE_URL = "/api/objects/v2tablecapabilitysecret"
OVERLAY_URL = "/api/objects/v2overlaycapabilitysecret"

MODEL_SPEC = {
    "schema_version": 1,
    "entrypoint": ["python", "-m", "fakemodel"],
    "inputs": {"prediction": "video", "context": "datatable"},
    "outputs": {"predictions": {"format": "parquet"}},
}

# The fake model's behavior is chosen by manifest.parameters.mode.
MODEL_MAIN = r"""
import argparse, json, os, signal, subprocess, sys, time

parser = argparse.ArgumentParser()
parser.add_argument("--manifest", required=True)
parser.add_argument("--out", required=True)
args = parser.parse_args()
with open(args.manifest, encoding="utf-8") as handle:
    manifest = json.load(handle)
params = manifest["parameters"]
mode = params.get("mode", "ok")
probe = params.get("probe")

def write_probe(extra):
    if probe:
        record = {
            "pid": os.getpid(),
            "pgid": os.getpgid(0),
            "cwd": os.getcwd(),
            "argv": sys.argv,
            "env_has_token": "LODGE_RUNNER_TOKEN" in os.environ,
            "manifest": manifest,
            "inputs": {
                item["role"]: open(item["path"], "rb").read().hex()
                for item in manifest["inputs"]
            },
        }
        record.update(extra)
        with open(probe + ".tmp", "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        os.replace(probe + ".tmp", probe)

print(json.dumps({"phase": "loading", "percent": 5, "message": "loading model"}), flush=True)
print("plain line with " + manifest["inputs"][0]["url"], flush=True)
if mode == "ok":
    import pyarrow as pa
    import pyarrow.parquet as pq
    print(json.dumps({"phase": "inference", "percent": 150, "message": "m" * 3000}), flush=True)
    table = pa.table({"frame": [0, 1, 2], "label": ["a", "b", "c"]})
    pq.write_table(table, os.path.join(args.out, "predictions.parquet"))
    write_probe({})
    time.sleep(float(params.get("linger", 0.4)))
elif mode == "metrics":
    import pyarrow as pa
    import pyarrow.parquet as pq
    for step in range(3):
        metrics = {"loss": 1.0 / (step + 1), "accuracy": 0.5}
        print(json.dumps({"step": step, "metrics": metrics}), flush=True)
    mixed = {"bad name": 1, "nan": "x", "loss": 0.1}
    print(json.dumps({"step": 3, "metrics": mixed}), flush=True)
    print(json.dumps({"metrics": {"loss": 0.2}}), flush=True)
    table = pa.table({"frame": [0, 1, 2], "label": ["a", "b", "c"]})
    pq.write_table(table, os.path.join(args.out, "predictions.parquet"))
    write_probe({})
elif mode == "evaluate":
    with open(os.path.join(args.out, "metrics.json"), "w", encoding="utf-8") as handle:
        handle.write(params.get("metrics_text", '{"recall": 0.5, "events": 3}'))
    write_probe({})
elif mode == "train":
    import zipfile
    name = params.get("bundle_name", "model-bundle.zip")
    with zipfile.ZipFile(os.path.join(args.out, name), "w") as archive:
        archive.writestr("lodge-model.json", "{}")
        archive.writestr("weights.bin", bytes(range(256)) * 16)
    if params.get("metrics_text"):
        with open(os.path.join(args.out, "metrics.json"), "w", encoding="utf-8") as handle:
            handle.write(params["metrics_text"])
elif mode == "overlay":
    write_probe({"overlaid": open(params["file"], encoding="utf-8").read()})
elif mode == "noisy":
    for index in range(20000):
        print("line %05d " % index + "x" * 90, flush=True)
elif mode == "fail":
    for index in range(60):
        print(f"stderr line {index}", file=sys.stderr, flush=True)
    sys.exit(3)
elif mode == "no_output":
    pass
elif mode == "symlink_output":
    os.symlink("/etc/hosts", os.path.join(args.out, "predictions.parquet"))
elif mode in ("hang", "ignore_term"):
    if mode == "ignore_term":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    write_probe({"grandchild": grandchild.pid})
    print(json.dumps({"phase": "inference", "percent": 10}), flush=True)
    time.sleep(600)
"""


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bundle_files(spec: dict[str, Any] | None = None) -> dict[str, bytes]:
    return {
        "lodge-model.json": json.dumps(spec or MODEL_SPEC).encode(),
        "fakemodel/__init__.py": b"",
        "fakemodel/__main__.py": MODEL_MAIN.encode(),
    }


def make_tar_gz(
    files: dict[str, bytes], extra: Callable[[tarfile.TarFile], None] | None = None
) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
        if extra is not None:
            extra(tar)
    return buffer.getvalue()


def make_zip(files: dict[str, bytes], symlinks: dict[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        for name, target in (symlinks or {}).items():
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o120777 << 16
            archive.writestr(info, target)
    return buffer.getvalue()


def add_member(tar: tarfile.TarFile, name: str, kind: bytes, linkname: str = "") -> None:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = linkname
    tar.addfile(info)


class ChunkStream(httpx.SyncByteStream):
    """Streams a body in small chunks, optionally failing like a dropped connection."""

    def __init__(self, data: bytes, *, drop: bool = False) -> None:
        self._data = data
        self._drop = drop

    def __iter__(self) -> Iterator[bytes]:
        for offset in range(0, len(self._data), 100):
            yield self._data[offset : offset + 100]
        if self._drop:
            raise httpx.ReadError("connection reset by peer")


class Blob:
    def __init__(self, data: bytes, *, ranges: bool = True, drop_first_after: int | None = None):
        self.data = data
        self.ranges = ranges
        self.drop_first_after = drop_first_after
        self.requests: list[dict[str, Any]] = []


class FakeLodge:
    """Records every call and answers like Lodge's runner API."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.claim_responses: list[Any] = []
        self.blobs: dict[str, Blob] = {}
        self.heartbeats: list[dict[str, Any]] = []
        self.heartbeat_status: Callable[[dict[str, Any]], httpx.Response] | None = None
        self.metric_batches: list[dict[str, Any]] = []
        self.metrics_responses: list[httpx.Response] = []
        self.uploads: dict[str, bytes] = {}
        self.upload_headers: list[tuple[str, dict[str, str]]] = []
        self.completes: list[dict[str, Any]] = []
        self.complete_responses: list[httpx.Response] = []
        self.claim_bodies: list[dict[str, Any]] = []
        self.auth_headers: list[tuple[str, str | None]] = []

    def upload_headers_for(self, name: str) -> dict[str, str]:
        return next(headers for uploaded, headers in self.upload_headers if uploaded == name)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        with self.lock:
            self.auth_headers.append((path, request.headers.get("Authorization")))
        if path in self.blobs:
            return self._serve_blob(self.blobs[path], request)
        if path.startswith(("/api/media/", "/api/objects/")):
            return httpx.Response(404, json={"detail": "not found"})
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"detail": "invalid runner token"})
        if path == "/api/model-runners/claim":
            return self._claim(request)
        match = re.fullmatch(
            r"/api/model-runners/runs/([^/]+)/(heartbeat|metrics|complete|outputs/.+)", path
        )
        if match is None:
            return httpx.Response(404, json={"detail": {"code": "not_found", "message": path}})
        action = match.group(2)
        if action == "heartbeat":
            body = json.loads(request.read())
            with self.lock:
                self.heartbeats.append(body)
            if self.heartbeat_status is not None:
                return self.heartbeat_status(body)
            return httpx.Response(200, json={"cancel_requested": False, "lease_expires_at": "x"})
        if action == "metrics":
            body = json.loads(request.read())
            with self.lock:
                self.metric_batches.append(body)
                if self.metrics_responses:
                    return self.metrics_responses.pop(0)
            return httpx.Response(200, json={"accepted": len(body["points"])})
        if action == "complete":
            body = json.loads(request.read())
            with self.lock:
                self.completes.append(body)
                if self.complete_responses:
                    return self.complete_responses.pop(0)
            return httpx.Response(200, json={"status": "accepted"})
        name = action.split("/", 1)[1]
        data = request.read()
        with self.lock:
            self.uploads[name] = data
            self.upload_headers.append((name, dict(request.headers)))
        return httpx.Response(
            200, json={"name": name, "sha256": sha256_hex(data), "size_bytes": len(data)}
        )

    def _claim(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            self.claim_bodies.append(json.loads(request.read()))
            item = self.claim_responses.pop(0) if self.claim_responses else None
        if item is None:
            return httpx.Response(204)
        if isinstance(item, httpx.Response):
            return item
        return httpx.Response(200, json=item)

    def _serve_blob(self, blob: Blob, request: httpx.Request) -> httpx.Response:
        range_header = request.headers.get("Range")
        with self.lock:
            blob.requests.append(
                {"range": range_header, "auth": request.headers.get("Authorization")}
            )
            drop = blob.drop_first_after
            blob.drop_first_after = None
        start = 0
        if range_header and blob.ranges:
            start = int(re.fullmatch(r"bytes=(\d+)-", range_header).group(1))
        body = blob.data[start:]
        if start:
            status = 206
            headers = {"Content-Range": f"bytes {start}-{len(blob.data) - 1}/{len(blob.data)}"}
        else:
            status, headers = 200, {}
        if drop is not None:
            return httpx.Response(
                status, headers=headers, stream=ChunkStream(body[:drop], drop=True)
            )
        return httpx.Response(status, headers=headers, stream=ChunkStream(body))


def make_claim(
    *,
    bundle: bytes,
    video: bytes,
    table: bytes,
    params: dict[str, Any] | None = None,
    artifact_format: str = "tar.gz",
    max_runtime: float = 60,
    interval: float = 0.05,
    bundle_sha: str | None = None,
    video_sha: str | None | bool = True,
) -> dict[str, Any]:
    run_id = str(uuid.uuid4())
    return {
        "run_id": run_id,
        "lease_token": "c" * 32,
        "lease_expires_at": "2026-10-15T00:00:00Z",
        "heartbeat_interval_seconds": interval,
        "manifest": {
            "schema_version": 1,
            "run_id": run_id,
            "run_kind": "batch_predict",
            "model_id": str(uuid.uuid4()),
            "runner_label": LABEL,
            "model_version": {
                "id": str(uuid.uuid4()),
                "version": 3,
                "artifact_sha256": bundle_sha or sha256_hex(bundle),
                "artifact_size_bytes": len(bundle),
                "artifact_format": artifact_format,
                "artifact_url": BUNDLE_URL,
            },
            "parameters": params or {},
            "max_runtime_seconds": max_runtime,
            "inputs": [
                {
                    "role": "prediction",
                    "kind": "video",
                    "url": VIDEO_URL,
                    "content_type": "video/mp4",
                    "size_bytes": len(video),
                    "sha256": sha256_hex(video) if video_sha is True else video_sha,
                    "duration_seconds": 1.5,
                    "filename": "game.mp4",
                },
                {
                    "role": "context",
                    "kind": "datatable",
                    "url": TABLE_URL,
                    "content_type": "application/x-parquet",
                    "size_bytes": len(table),
                    "sha256": sha256_hex(table),
                    "duration_seconds": None,
                    "filename": "context.parquet",
                    "row_count": 2,
                },
            ],
            "outputs": {"predictions": {"format": "parquet"}},
        },
    }


def make_config(workdir: Path, **overrides: Any) -> HostConfig:
    values: dict[str, Any] = {
        "base_url": BASE_URL,
        "token": TOKEN,
        "environments": {LABEL: Path(sys.executable)},
        "workdir": workdir,
        "idle_initial_seconds": 0.01,
        "idle_max_seconds": 0.04,
        "once": True,
        "terminate_grace_seconds": 1.0,
        "retry": RetryPolicy(attempts=4, base_seconds=0.01, max_seconds=0.05),
        "process_poll_seconds": 0.05,
        "download_chunk_bytes": 64,
    }
    values.update(overrides)
    return HostConfig(**values)


def child_environ() -> dict[str, str]:
    import os

    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LODGE_RUNNER_TOKEN": TOKEN}


def run_host(
    fake: FakeLodge,
    workdir: Path,
    *,
    shutdown: threading.Event | None = None,
    **overrides: Any,
) -> int:
    from lodge_runner_host.client import LodgeClient
    from lodge_runner_host.runner import RunnerHost

    config = make_config(workdir, **overrides)
    client = LodgeClient(BASE_URL, TOKEN, config.retry, transport=fake.transport())
    try:
        host = RunnerHost(config, client, shutdown or threading.Event(), child_environ())
        return host.run()
    finally:
        client.close()
