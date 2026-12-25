"""Shared writers for the public tutorial downloads under docs-site/static/downloads.

Each tutorial exporter builds a mapping of output path to bytes. These helpers
turn rows into CSV, pack a byte-identical archive, and either write the files
or, with ``--check``, fail when the committed files have drifted.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

ZipTimestamp = tuple[int, int, int, int, int, int]


def _csv_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else value


def table_csv(rows: Sequence[Mapping[str, Any]]) -> str:
    """Write rows as CSV with every column any row has, in first-seen order."""
    columns = list(dict.fromkeys(column for row in rows for column in row))
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({column: _csv_value(row.get(column)) for column in columns})
    return stream.getvalue()


def deterministic_zip(files: Mapping[Path, bytes], timestamp: ZipTimestamp) -> bytes:
    """Pack files by name with a fixed timestamp and mode so the bytes never change."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path, data in sorted(files.items(), key=lambda item: item[0].name):
            info = zipfile.ZipInfo(path.name, timestamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            bundle.writestr(info, data)
    return archive.getvalue()


def stale_paths(outputs: Mapping[Path, bytes]) -> list[Path]:
    """Return each output that is missing or differs from its committed file."""
    return [
        path for path, data in outputs.items() if not path.exists() or path.read_bytes() != data
    ]


def run_export_cli(
    expected_outputs: Callable[[], Mapping[Path, bytes]], root: Path, description: str | None
) -> int:
    """Write the outputs, or with --check fail when the committed files are stale."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--check", action="store_true", help="fail when committed exports drift")
    args = parser.parse_args()
    outputs = expected_outputs()
    if args.check:
        stale = stale_paths(outputs)
        if stale:
            parser.error(
                "stale tutorial exports: "
                + ", ".join(str(path.relative_to(root)) for path in stale)
            )
        return 0
    for path, data in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return 0
