"""Measure compiled-row identity/key reuse at 100k-row cardinality.

The row loop must prefetch existing state before compiling. Before the
identity cache, that prefetch pass normalized and hashed every identity, then
the compiler normalized and hashed the same identity again. The compiled path
now carries the already validated identity and byte-identical key into the
compiler. This benchmark records parity, CPU, wall time, traced allocations,
and process peak RSS for the old duplicate work versus the cached work.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import resource
import sys
import time
import tracemalloc
import uuid
from pathlib import Path
from typing import Any, Callable

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key_with_datatable_prefix,
    _safe_row_key,
)

DEFAULT_ARTIFACT = Path("backend/tests/fixtures/tabular_compiled_primitives.json")
_MAXRSS_TO_MB = 1 / (1024 * 1024) if sys.platform == "darwin" else 1 / 1024


def _checksum(keys: list[str]) -> str:
    return hashlib.sha256(json.dumps(keys, separators=(",", ":")).encode()).hexdigest()


def _measure(
    rows: list[dict[str, Any]],
    *,
    datatable_id: uuid.UUID,
    validation: MappingValidation,
) -> dict[str, Any]:
    prefix = (
        '{"datatable_id":' + json.dumps(str(datatable_id), separators=(",", ":")) + ',"identity":'
    )

    def legacy() -> list[str]:
        keys: list[str] = []
        for row in rows:
            prefetched_key = _safe_row_key(
                datatable_id=datatable_id,
                validation=validation,
                row=row,
            )
            identities = _identity_values(
                row,
                validation.identity_columns,
                allow_blank_values=validation.allow_blank_identity_values,
            )
            compiled_key = _row_key_with_datatable_prefix(prefix, identities)
            if prefetched_key != compiled_key:
                raise AssertionError("duplicate identity work changed the row key")
            keys.append(compiled_key)
        return keys

    def cached() -> list[str]:
        keys: list[str] = []
        for row in rows:
            identities = _identity_values(
                row,
                validation.identity_columns,
                allow_blank_values=validation.allow_blank_identity_values,
            )
            keys.append(_row_key_with_datatable_prefix(prefix, identities))
        return keys

    old_keys = legacy()
    new_keys = cached()
    old_checksum = _checksum(old_keys)
    new_checksum = _checksum(new_keys)
    if old_checksum != new_checksum:
        raise AssertionError("cached identity keys differ from legacy keys")
    del old_keys, new_keys

    def timed(operation: Callable[[], list[str]]) -> tuple[float, float, int]:
        gc.collect()
        tracemalloc.start()
        started_wall = time.perf_counter()
        started_cpu = time.process_time()
        keys = operation()
        wall_seconds = time.perf_counter() - started_wall
        cpu_seconds = time.process_time() - started_cpu
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        del keys
        return wall_seconds, cpu_seconds, peak_bytes

    legacy_measurements = [timed(legacy) for _ in range(3)]
    cached_measurements = [timed(cached) for _ in range(3)]
    legacy_wall, legacy_cpu, legacy_peak = min(legacy_measurements)
    cached_wall, cached_cpu, cached_peak = min(cached_measurements)
    return {
        "legacy_checksum": old_checksum,
        "cached_checksum": new_checksum,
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
        "legacy_hash_operations": len(rows) * 2,
        "cached_hash_operations": len(rows),
        "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * _MAXRSS_TO_MB,
    }


def run_benchmark(*, rows: int) -> dict[str, Any]:
    datatable_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    validation = MappingValidation(
        entity_type="game",
        identity_columns=["game_id", "season"],
        name_column="name",
        property_mappings=[],
        relationship_mappings=[],
    )
    source_rows = [
        {"game_id": index, "season": index % 8, "name": f"Game {index}"}
        for index in range(rows)
    ]
    return {
        "config": {"rows": rows, "iterations": 3},
        "contract": {
            "cached_identity": "one normalization and one SHA-256 row key per row",
            "legacy_identity": "prefetch normalization+hash plus compiler normalization+hash",
            "checksum": "sha256(canonical-json-row-keys)",
        },
        "result": _measure(source_rows, datatable_id=datatable_id, validation=validation),
    }


def _verify_against_artifact(result: dict[str, Any], artifact: dict[str, Any]) -> None:
    actual = result["result"]
    expected = artifact["result"]
    for key in (
        "legacy_checksum",
        "cached_checksum",
        "checksum_equal",
        "legacy_hash_operations",
        "cached_hash_operations",
    ):
        if actual[key] != expected[key]:
            raise AssertionError(f"{key} differs from checked-in artifact")
    thresholds = artifact["thresholds"]
    if actual["cached_to_legacy_wall_ratio"] > thresholds["max_wall_ratio"]:
        raise AssertionError("cached identity wall ratio exceeds threshold")
    if actual["cached_to_legacy_cpu_ratio"] > thresholds["max_cpu_ratio"]:
        raise AssertionError("cached identity CPU ratio exceeds threshold")
    if actual["cached_to_legacy_peak_ratio"] > thresholds["max_peak_ratio"]:
        raise AssertionError("cached identity allocation ratio exceeds threshold")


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
