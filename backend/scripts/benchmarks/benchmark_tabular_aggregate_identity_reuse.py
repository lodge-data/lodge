"""Benchmark aggregate relationship identity/key reuse on wide fanout rows."""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import sys
import time
import tracemalloc
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, cast
from uuid import UUID

from backend.modules.ontology.tabular_mapping.materialization.aggregate_relationships import (
    _source_row_keys_with_prepared_keys,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key,
)

DEFAULT_ARTIFACT = Path("backend/tests/fixtures/tabular_aggregate_identity_reuse.json")
SOURCE_COLUMNS = tuple(f"column_{index}" for index in range(32))
IDENTITY_COLUMNS = ("column_0", "column_1")
FANOUT = 4
BATCH_SIZE = 5_000
DATATABLE_ID = UUID("a0000155-0000-4000-9000-000000000155")
DATATABLE = SimpleNamespace(id=DATATABLE_ID)
VALIDATION = SimpleNamespace(
    identity_columns=list(IDENTITY_COLUMNS), allow_blank_identity_values=False
)
_MAXRSS_TO_MB = 1 / (1024 * 1024) if sys.platform == "darwin" else 1 / 1024


def _rows(count: int, *, archive: bool) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for index in range(count):
        identity: Any
        partition: Any
        if archive:
            identity = Decimal(index)
            partition = date(2026, 9, (index % 28) + 1)
        else:
            identity = index
            partition = f"partition-{index % 32}"
        result.append(
            {
                **{
                    column: index * 32 + column_index
                    for column_index, column in enumerate(SOURCE_COLUMNS)
                },
                "column_0": identity,
                "column_1": partition,
            }
        )
    return result


def _digest_update(digest: Any, row_key: str) -> None:
    payload = json.dumps(row_key, separators=(",", ":"))
    for _ in range(FANOUT):
        digest.update(payload.encode())


def _legacy(source_rows: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for offset in range(0, len(source_rows), BATCH_SIZE):
        batch = source_rows[offset : offset + BATCH_SIZE]
        prefetch_keys = {
            _row_key(DATATABLE_ID, _identity_values(row, list(IDENTITY_COLUMNS))) for row in batch
        }
        if not prefetch_keys:
            continue
        for row in batch:
            identities = _identity_values(row, list(IDENTITY_COLUMNS))
            _digest_update(digest, _row_key(DATATABLE_ID, identities))
    return digest.hexdigest()


def _cached(source_rows: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for offset in range(0, len(source_rows), BATCH_SIZE):
        batch = source_rows[offset : offset + BATCH_SIZE]
        prefetch_keys, prepared_rows = _source_row_keys_with_prepared_keys(
            batch,
            datatable=cast(Any, DATATABLE),
            validation=cast(Any, VALIDATION),
        )
        if not prefetch_keys:
            continue
        for prepared in prepared_rows:
            if prepared is None:
                continue
            _digest_update(digest, prepared)
    return digest.hexdigest()


def _measure(source_rows: list[dict[str, Any]]) -> dict[str, Any]:
    legacy_checksum = _legacy(source_rows)
    cached_checksum = _cached(source_rows)
    if legacy_checksum != cached_checksum:
        raise AssertionError("aggregate identity checksums differ")

    def timed(operation: Callable[[list[dict[str, Any]]], str]) -> tuple[float, float, int]:
        tracemalloc.start()
        started_wall = time.perf_counter()
        started_cpu = time.process_time()
        checksum = operation(source_rows)
        wall = time.perf_counter() - started_wall
        cpu = time.process_time() - started_cpu
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        if checksum != legacy_checksum:
            raise AssertionError("timed aggregate identity checksum differs")
        return wall, cpu, peak

    legacy_wall, legacy_cpu, legacy_peak = timed(_legacy)
    cached_wall, cached_cpu, cached_peak = timed(_cached)
    return {
        "legacy_checksum": legacy_checksum,
        "cached_checksum": cached_checksum,
        "checksum_equal": True,
        "legacy_wall_seconds": legacy_wall,
        "cached_wall_seconds": cached_wall,
        "cached_to_legacy_wall_ratio": cached_wall / legacy_wall,
        "legacy_process_cpu_seconds": legacy_cpu,
        "cached_process_cpu_seconds": cached_cpu,
        "cached_to_legacy_cpu_ratio": cached_cpu / legacy_cpu,
        "legacy_peak_traced_bytes": legacy_peak,
        "cached_peak_traced_bytes": cached_peak,
        "cached_to_legacy_peak_ratio": cached_peak / legacy_peak,
        "rows": len(source_rows),
        "source_columns": len(SOURCE_COLUMNS),
        "fanout": FANOUT,
    }


def run_benchmark(*, rows: int) -> dict[str, Any]:
    return {
        "config": {
            "rows": rows,
            "source_columns": len(SOURCE_COLUMNS),
            "identity_columns": len(IDENTITY_COLUMNS),
            "fanout": FANOUT,
            "batch_size": BATCH_SIZE,
        },
        "shapes": {
            "native": _measure(_rows(rows, archive=False)),
            "archive": _measure(_rows(rows, archive=True)),
        },
        "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * _MAXRSS_TO_MB,
    }


def _verify(result: dict[str, Any], artifact: dict[str, Any]) -> None:
    if result["config"] != artifact["config"]:
        raise AssertionError("benchmark config differs from checked-in artifact")
    for shape, expected in artifact["shapes"].items():
        actual = result["shapes"][shape]
        for key in ("legacy_checksum", "cached_checksum", "checksum_equal", "rows", "fanout"):
            if actual[key] != expected[key]:
                raise AssertionError(f"{shape} {key} differs from checked-in artifact")
        thresholds = artifact["thresholds"]
        if actual["cached_to_legacy_wall_ratio"] > thresholds["max_wall_ratio"]:
            raise AssertionError(f"{shape} aggregate identity wall ratio exceeds threshold")
        if actual["cached_to_legacy_cpu_ratio"] > thresholds["max_cpu_ratio"]:
            raise AssertionError(f"{shape} aggregate identity CPU ratio exceeds threshold")
        if actual["cached_to_legacy_peak_ratio"] > thresholds["max_peak_ratio"]:
            raise AssertionError(f"{shape} aggregate identity peak ratio exceeds threshold")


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
        _verify(result, json.loads(args.artifact.read_text()))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
