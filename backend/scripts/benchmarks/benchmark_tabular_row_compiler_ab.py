"""Measure legacy source-row copies against the materializer fast path.

The benchmark is deliberately limited to the source-row contract shared by
the compiled and fallback materializers. It proves that native transaction
rows can be borrowed, while archive-shaped values still receive an isolated,
JSON-safe copy with the legacy output bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from backend.modules.ontology.tabular_mapping.common import (
    _json_safe,
    _json_safe_source_row,
)

DEFAULT_ARTIFACT = Path("backend/tests/fixtures/tabular_row_compiler_ab.json")
NATIVE_COLUMNS = tuple(f"column_{index}" for index in range(32))
FALLBACK_COLUMNS = ("id", "when", "amount", "token", "tags", "metadata")


def _native_rows(count: int) -> list[dict[str, Any]]:
    return [
        {column: index * 32 + column_index for column_index, column in enumerate(NATIVE_COLUMNS)}
        for index in range(count)
    ]


def _fallback_rows(count: int) -> list[dict[str, Any]]:
    return [
        {
            "id": index,
            "when": datetime(2026, 9, 3, 12, 0, index % 60),
            "amount": Decimal(f"{index}.125"),
            "token": uuid.UUID("00000000-0000-0000-0000-000000000001"),
            "tags": ("archive", index % 5),
            "metadata": {"source": "archive", "valid": True},
        }
        for index in range(count)
    ]


def _legacy_source_row(row: dict[str, Any], columns: tuple[str, ...]) -> dict[str, Any]:
    return {column: _json_safe(row.get(column)) for column in columns}


def _checksum(rows: list[dict[str, Any]]) -> str:
    encoded = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _measure(
    rows: list[dict[str, Any]],
    columns: tuple[str, ...],
    *,
    native: bool,
    iterations: int,
) -> tuple[float, float, bool]:
    legacy_output = [_legacy_source_row(row, columns) for row in rows]
    fast_output = [_json_safe_source_row(row, columns, assume_native=native) for row in rows]
    checksum = _checksum(legacy_output)
    if checksum != _checksum(fast_output):
        raise AssertionError("legacy and fast source-row checksums differ")
    if any((output is row) is not native for output, row in zip(fast_output, rows)):
        raise AssertionError("source-row aliasing contract changed")
    if not native:
        fast_output[0]["metadata"]["source"] = "mutated"
        if rows[0]["metadata"]["source"] != "archive":
            raise AssertionError("fallback output aliases nested source data")

    legacy_times: list[float] = []
    fast_times: list[float] = []
    for _ in range(iterations):
        started = time.perf_counter()
        for row in rows:
            _legacy_source_row(row, columns)
        legacy_times.append(time.perf_counter() - started)
        started = time.perf_counter()
        for row in rows:
            _json_safe_source_row(row, columns, assume_native=native)
        fast_times.append(time.perf_counter() - started)
    legacy_seconds = min(legacy_times)
    fast_seconds = min(fast_times)
    return legacy_seconds, fast_seconds, native


def run_benchmark(*, rows: int, iterations: int) -> dict[str, Any]:
    cases = (
        ("native", _native_rows(rows), NATIVE_COLUMNS, True),
        ("fallback", _fallback_rows(rows), FALLBACK_COLUMNS, False),
    )
    output: dict[str, Any] = {
        "contract": {
            "checksum": "sha256(canonical-json-output)",
            "native_aliases_source_rows": True,
            "fallback_copies_source_rows": True,
        },
        "config": {"rows": rows, "iterations": iterations},
        "cases": {},
    }
    for name, source_rows, columns, native in cases:
        legacy_seconds, fast_seconds, aliases_source = _measure(
            source_rows,
            columns,
            native=native,
            iterations=iterations,
        )
        legacy_output = [_legacy_source_row(row, columns) for row in source_rows]
        fast_output = [
            _json_safe_source_row(row, columns, assume_native=native) for row in source_rows
        ]
        output["cases"][name] = {
            "legacy_checksum": _checksum(legacy_output),
            "fast_checksum": _checksum(fast_output),
            "checksum_equal": True,
            "fast_aliases_source_rows": aliases_source,
            "legacy_seconds": legacy_seconds,
            "fast_seconds": fast_seconds,
            "fast_to_legacy_ratio": fast_seconds / legacy_seconds,
        }
    return output


def _verify_against_artifact(result: dict[str, Any], artifact: dict[str, Any]) -> None:
    for name, expected in artifact["cases"].items():
        actual = result["cases"][name]
        for key in (
            "legacy_checksum",
            "fast_checksum",
            "checksum_equal",
            "fast_aliases_source_rows",
        ):
            if actual[key] != expected[key]:
                raise AssertionError(f"{name} {key} differs from checked-in artifact")
    thresholds = artifact["thresholds"]
    native_ratio = result["cases"]["native"]["fast_to_legacy_ratio"]
    fallback_ratio = result["cases"]["fallback"]["fast_to_legacy_ratio"]
    if native_ratio > thresholds["native_max_ratio"]:
        raise AssertionError(f"native fast path ratio {native_ratio:.3f} exceeds threshold")
    if fallback_ratio > thresholds["fallback_max_ratio"]:
        raise AssertionError(f"fallback ratio {fallback_ratio:.3f} exceeds threshold")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=20_000)
    parser.add_argument("--iterations", type=int, default=7)
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.rows < 1 or args.iterations < 1:
        parser.error("--rows and --iterations must be positive")
    result = run_benchmark(rows=args.rows, iterations=args.iterations)
    if args.verify:
        _verify_against_artifact(result, json.loads(args.artifact.read_text()))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
