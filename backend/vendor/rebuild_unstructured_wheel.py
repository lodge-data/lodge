"""Widen a verified upstream wheel's filelock requirement without changing its code."""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import zipfile
from pathlib import Path

UPSTREAM_SHA256 = "4624145cb102296425ed0c4917711f8068746680f73718ac819b54568a5d293e"
OLD_REQUIREMENT = b"Requires-Dist: filelock<4.0.0,>=3.12.0"
NEW_REQUIREMENT = b"Requires-Dist: filelock<5.0.0,>=4.2.6"


def rebuild(source: Path, output: Path) -> None:
    if hashlib.sha256(source.read_bytes()).hexdigest() != UPSTREAM_SHA256:
        raise ValueError("The upstream wheel does not match the pinned SHA-256")
    with zipfile.ZipFile(source) as upstream, zipfile.ZipFile(output, "x") as patched:
        rows: list[tuple[str, str, str]] = []
        record_info = None
        metadata_count = 0
        for info in upstream.infolist():
            if info.filename.endswith(".dist-info/RECORD"):
                if record_info is not None:
                    raise ValueError("The wheel contains multiple RECORD files")
                record_info = info
                continue
            data = upstream.read(info.filename)
            if info.filename.endswith(".dist-info/METADATA"):
                if data.count(OLD_REQUIREMENT) != 1:
                    raise ValueError("The upstream filelock requirement changed")
                data = data.replace(OLD_REQUIREMENT, NEW_REQUIREMENT)
                metadata_count += 1
            patched.writestr(info, data)
            if not info.is_dir():
                digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=")
                rows.append((info.filename, f"sha256={digest.decode()}", str(len(data))))
        if record_info is None or metadata_count != 1:
            raise ValueError("The wheel must contain exactly one METADATA and RECORD")
        rows.append((record_info.filename, "", ""))
        record = io.StringIO(newline="")
        csv.writer(record, lineterminator="\n").writerows(rows)
        patched.writestr(record_info, record.getvalue().encode())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Original unstructured 0.27.5 wheel")
    parser.add_argument("output", type=Path, help="Path for the new wheel; must not already exist")
    args = parser.parse_args()
    rebuild(args.source, args.output)


if __name__ == "__main__":
    main()
