"""Download a published standard model to an operator-provisioned machine."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import uuid
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import httpx

from .config import ConfigError, read_token_file, validate_base_url

_CHUNK = 8 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")


def download_model(
    client: httpx.Client,
    model_id: str,
    expected_spec: str,
    destination: Path,
    *,
    source_dir: Path | None = None,
    port: int | None = None,
) -> None:
    """Download every declared byte and activate only a fully verified directory."""
    uuid.UUID(model_id)
    if not _SHA256.fullmatch(expected_spec):
        raise ConfigError("A reviewed specification SHA-256 is required")
    response = client.get("/api/model-runners/standard-models")
    response.raise_for_status()
    catalog = response.json()
    if not isinstance(catalog, list) or any(not isinstance(item, dict) for item in catalog):
        raise ConfigError("The standard model catalog is invalid")
    models = [item for item in catalog if item.get("id") == model_id]
    if len(models) != 1:
        raise ConfigError("The requested standard model is unavailable")
    spec = models[0]["specification"]
    if not isinstance(spec, dict):
        raise ConfigError("The standard model specification is invalid")
    spec_bytes = json.dumps(
        spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    if hashlib.sha256(spec_bytes).hexdigest() != expected_spec:
        raise ConfigError("The model specification differs from the reviewed SHA-256")
    manifest = spec.get("manifest")
    entries = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ConfigError("The complete standard model manifest is required")
    files = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ConfigError("The model manifest contains an invalid file")
        name, digest, size = entry.get("path"), entry.get("sha256"), entry.get("size_bytes")
        if not isinstance(name, str) or "\\" in name:
            raise ConfigError("The model manifest contains an invalid path")
        path = PurePosixPath(name)
        if (
            path.is_absolute()
            or not path.parts
            or any(part in {".", ".."} for part in path.parts)
            or str(path) != name
            or name in seen
            or not isinstance(digest, str)
            or not _SHA256.fullmatch(digest)
            or type(size) is not int
            or size < 1
        ):
            raise ConfigError("The model manifest contains an invalid file")
        files.append((name, digest, size))
        seen.add(name)
    destination = destination.expanduser().absolute()
    if not re.fullmatch(r"/[A-Za-z0-9/._+-]+", str(destination)) or ".." in destination.parts:
        raise ConfigError("The model directory must be an absolute path without spaces")
    if sum(size for _, _, size in files) > shutil.disk_usage(destination.parent).free:
        raise ConfigError("The machine does not have enough free space for the complete model")
    destination.mkdir(mode=0o700, parents=False, exist_ok=False)
    complete = False
    try:
        model_dir = destination / "model"
        model_dir.mkdir(mode=0o700)
        (destination / "specification.json").write_bytes(spec_bytes)
        if source_dir is not None:
            write_inference_config(destination, spec, expected_spec, source_dir, port)
        for name, digest, size in files:
            print(f"Downloading {name} ({size} bytes)", flush=True)
            target = model_dir.joinpath(*PurePosixPath(name).parts)
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            checksum = hashlib.sha256()
            with target.open("xb") as output:
                for start in range(0, size, _CHUNK):
                    end = min(start + _CHUNK, size) - 1
                    part = client.get(
                        f"/api/model-runners/standard-models/{model_id}/artifacts/"
                        + quote(name, safe="/"),
                        headers={"Range": f"bytes={start}-{end}"},
                    )
                    part.raise_for_status()
                    if (
                        part.status_code != 206
                        or part.headers.get("content-range") != f"bytes {start}-{end}/{size}"
                        or part.headers.get("x-content-sha256") != digest
                        or len(part.content) != end - start + 1
                    ):
                        raise ConfigError("The server returned an incomplete model artifact range")
                    output.write(part.content)
                    checksum.update(part.content)
                    if end + 1 == size or (end + 1) % (256 * 1024 * 1024) == 0:
                        print(f"  {end + 1} of {size} bytes", flush=True)
                output.flush()
                os.fsync(output.fileno())
            if checksum.hexdigest() != digest:
                raise ConfigError(f"The complete model artifact failed verification: {name}")
        complete = True
    finally:
        if not complete:
            shutil.rmtree(destination)


def write_inference_config(
    destination: Path, spec: dict, expected_spec: str, source_dir: Path, port: int | None
) -> None:
    """Pin the installed serving source and model to one local runner service."""
    if port is None or not 1 <= port <= 65535:
        raise ConfigError("A local model service port between 1 and 65535 is required")
    source = source_dir.expanduser().resolve(strict=True)
    role = spec.get("role")
    service = {
        "entity_extractor": ("training/extractor/serving/server.py", "LODGE_M1_SERVING_TOKEN", 1),
        "resolution_scorer": ("training/m3/serving/server.py", "LODGE_M3_SERVING_TOKEN", 2048),
    }.get(role)
    if service is None or not (source / service[0]).is_file():
        raise ConfigError("The reviewed source directory does not contain this model service")
    checksum = hashlib.sha256()
    paths = sorted(path for path in source.rglob("*.py") if path.is_file())
    if not paths or any(path.is_symlink() for path in paths):
        raise ConfigError("The reviewed source directory contains unsafe files")
    for path in paths:
        relative = path.relative_to(source).as_posix().encode()
        checksum.update(len(relative).to_bytes(4, "big"))
        checksum.update(relative)
        checksum.update(path.read_bytes())
    config = {
        "services": [
            {
                "url": f"http://127.0.0.1:{port}",
                "token_env": service[1],
                "specification_file": str(destination / "specification.json"),
                "specification_sha256": expected_spec,
                "runtime_source_dir": str(source),
                "runtime_source_sha256": checksum.hexdigest(),
                "model_dir": str(destination / "model"),
                "max_request_rows": service[2],
                "max_request_bytes": 104_857_600,
            }
        ]
    }
    output = destination / "inference.json"
    with output.open("x", encoding="utf-8") as handle:
        os.chmod(output, 0o600)
        json.dump(config, handle, indent=2)
        handle.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--specification-sha256")
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--source-dir", type=Path, default=Path("/opt/lodge-runner/app"))
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if args.list == bool(args.model) or (
        not args.list
        and (not args.specification_sha256 or args.destination is None or args.port is None)
    ):
        parser.error("use --list or --model with --specification-sha256, --destination and --port")
    try:
        origin = validate_base_url(args.url)
        token = read_token_file(args.token_file)
        with httpx.Client(
            base_url=origin,
            headers={"Authorization": "Bearer " + token},
            timeout=httpx.Timeout(60.0, connect=10.0),
            follow_redirects=False,
        ) as client:
            if args.list:
                response = client.get("/api/model-runners/standard-models")
                response.raise_for_status()
                for row in response.json():
                    print(f"{row['id']}  {row['name']}  {row['specification_sha256']}")
            else:
                download_model(
                    client,
                    args.model,
                    args.specification_sha256,
                    args.destination,
                    source_dir=args.source_dir,
                    port=args.port,
                )
                print(f"Verified model files and specification in {args.destination}")
        return 0
    except (ConfigError, httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Standard model download failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
