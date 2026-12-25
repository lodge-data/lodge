"""Benchmark source-evidence normalization under wide-row relationship fanout.

The compiled relationship path already has a JSON-safe source-row view for
the contribution. This measures the old behavior, which re-normalized target
cells from the raw archive row for each relationship, against reusing that
view. The matrix is 100k rows, 32 source columns, and four relationship
targets per row.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import sys
import time
import tracemalloc
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

from backend.modules.ontology.tabular_mapping.common import (
    _json_safe_columns,
    _json_safe_source_row,
)

DEFAULT_ARTIFACT = Path("backend/tests/fixtures/tabular_source_evidence_fanout.json")
SOURCE_COLUMNS = tuple(f"column_{index}" for index in range(32))
TARGET_COLUMNS = ("column_4", "column_5")
FANOUT = 4
_MAXRSS_TO_MB = 1 / (1024 * 1024) if sys.platform == "darwin" else 1 / 1024


def _rows(count: int) -> list[dict[str, Any]]:
    return [
        {
            **{
                column: Decimal(index * 32 + column_index)
                for column_index, column in enumerate(SOURCE_COLUMNS)
            },
            "column_4": date(2026, 9, (index % 28) + 1),
            "column_5": datetime(2026, 9, 3, 12, 0, index % 60),
        }
        for index in range(count)
    ]


def _digest_update(
    digest: Any,
    source_row: dict[str, Any],
    target_values: list[tuple[Any, ...]],
) -> None:
    digest.update(
        json.dumps(
            (source_row, target_values),
            default=str,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    )


def _measure(source_rows: list[dict[str, Any]]) -> dict[str, Any]:
    def legacy() -> str:
        digest = hashlib.sha256()
        for row in source_rows:
            source_row = _json_safe_source_row(row, SOURCE_COLUMNS)
            targets = [_json_safe_columns(row, TARGET_COLUMNS) for _ in range(FANOUT)]
            _digest_update(digest, source_row, targets)
        return digest.hexdigest()

    def cached() -> str:
        digest = hashlib.sha256()
        for row in source_rows:
            source_row = _json_safe_source_row(row, SOURCE_COLUMNS)
            targets = [_json_safe_columns(source_row, TARGET_COLUMNS) for _ in range(FANOUT)]
            _digest_update(digest, source_row, targets)
        return digest.hexdigest()

    old_checksum = legacy()
    cached_checksum = cached()
    if old_checksum != cached_checksum:
        raise AssertionError("source evidence checksums differ")

    def timed(operation: Callable[[], str]) -> tuple[float, float, int]:
        tracemalloc.start()
        started_wall = time.perf_counter()
        started_cpu = time.process_time()
        checksum = operation()
        wall = time.perf_counter() - started_wall
        cpu = time.process_time() - started_cpu
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        if checksum != old_checksum:
            raise AssertionError("timed source evidence checksum differs")
        return wall, cpu, peak

    old_wall, old_cpu, old_peak = timed(legacy)
    cached_wall, cached_cpu, cached_peak = timed(cached)
    return {
        "legacy_checksum": old_checksum,
        "cached_checksum": cached_checksum,
        "checksum_equal": True,
        "legacy_wall_seconds": old_wall,
        "cached_wall_seconds": cached_wall,
        "cached_to_legacy_wall_ratio": cached_wall / old_wall,
        "legacy_process_cpu_seconds": old_cpu,
        "cached_process_cpu_seconds": cached_cpu,
        "cached_to_legacy_cpu_ratio": cached_cpu / old_cpu,
        "legacy_peak_traced_bytes": old_peak,
        "cached_peak_traced_bytes": cached_peak,
        "cached_to_legacy_peak_ratio": cached_peak / old_peak,
        "rows": len(source_rows),
        "source_columns": len(SOURCE_COLUMNS),
        "fanout": FANOUT,
        "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * _MAXRSS_TO_MB,
    }


def run_benchmark(*, rows: int) -> dict[str, Any]:
    return {
        "config": {"rows": rows, "source_columns": len(SOURCE_COLUMNS), "fanout": FANOUT},
        "result": _measure(_rows(rows)),
    }


def _verify_against_artifact(result: dict[str, Any], artifact: dict[str, Any]) -> None:
    actual = result["result"]
    expected = artifact["result"]
    for key in (
        "legacy_checksum",
        "cached_checksum",
        "checksum_equal",
        "rows",
        "source_columns",
        "fanout",
    ):
        if actual[key] != expected[key]:
            raise AssertionError(f"{key} differs from checked-in artifact")
    thresholds = artifact["thresholds"]
    if actual["cached_to_legacy_wall_ratio"] > thresholds["max_wall_ratio"]:
        raise AssertionError("cached source evidence wall ratio exceeds threshold")
    if actual["cached_to_legacy_cpu_ratio"] > thresholds["max_cpu_ratio"]:
        raise AssertionError("cached source evidence CPU ratio exceeds threshold")
    if actual["cached_to_legacy_peak_ratio"] > thresholds["max_peak_ratio"]:
        raise AssertionError("cached source evidence allocation ratio exceeds threshold")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.rows < 1:
        parser.error("--rows must be positive")
    result = run_benchmark(rows=args.rows)
    if args.verify:
        _verify_against_artifact(result, json.loads(args.artifact.read_text()))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
