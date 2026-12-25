"""Package reviewed model-serving source without adding it to the API import path."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import tarfile
from pathlib import Path


def reviewed_files(root: Path, manifest: dict[str, str]) -> dict[str, bytes]:
    result = {}
    for name, expected in sorted(manifest.items()):
        relative = Path(name)
        if (
            relative.is_absolute()
            or not relative.parts
            or ".." in relative.parts
            or relative.parts[0] != "training"
        ):
            raise ValueError("Runtime source manifest contains an unsafe path")
        path = root / relative
        if (
            path.is_symlink()
            or not path.is_file()
            or not path.resolve().is_relative_to(root.resolve())
        ):
            raise ValueError(f"Runtime source missing: {name}")
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != expected:
            raise ValueError(f"Reviewed runtime source changed: {name}")
        result[name] = payload
    return result


def runtime_archive(root: Path, manifest: dict[str, str]) -> bytes:
    """Create reproducible source bytes from the exact reviewed file set."""
    result = io.BytesIO()
    with gzip.GzipFile(fileobj=result, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
            for name, payload in reviewed_files(root, manifest).items():
                item = tarfile.TarInfo(name)
                item.size = len(payload)
                item.mode = 0o644
                item.mtime = item.uid = item.gid = 0
                item.uname = item.gname = "root"
                archive.addfile(item, io.BytesIO(payload))
    return result.getvalue()


def verify_runtime_archive(payload: bytes, manifest: dict[str, str]) -> None:
    """Reject changed, duplicate, missing, or extra files without extracting them."""
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        for item in archive:
            if (
                not item.isfile()
                or item.name in seen
                or item.name not in manifest
                or item.size > 2 * 1024 * 1024
            ):
                raise ValueError("Standard runtime archive contains an unexpected entry")
            stream = archive.extractfile(item)
            if stream is None or hashlib.sha256(stream.read()).hexdigest() != manifest[item.name]:
                raise ValueError(f"Standard runtime archive changed: {item.name}")
            seen.add(item.name)
    if seen != set(manifest):
        raise ValueError("Standard runtime archive is incomplete")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--native-manifest", required=True, type=Path)
    parser.add_argument("--runtime-manifest", required=True, type=Path)
    parser.add_argument("--native-root", required=True, type=Path)
    parser.add_argument("--archive", required=True, type=Path)
    args = parser.parse_args()
    native = reviewed_files(args.source_root, json.loads(args.native_manifest.read_text()))
    archive = runtime_archive(args.source_root, json.loads(args.runtime_manifest.read_text()))
    for name, payload in native.items():
        target = args.native_root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    args.archive.write_bytes(archive)


if __name__ == "__main__":
    main()
