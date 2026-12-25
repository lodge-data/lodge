"""Compare Entity-model construction with direct validated COPY values.

The common row compiler has already validated mapping fields, source values,
and projection columns. This benchmark measures the remaining output-building
step at production-shaped cardinality: the legacy path constructs an Entity
and serializes it back to a column dictionary; the direct path keeps the
validated dictionary that COPY consumes.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import sys
import time
import tracemalloc
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import entities

DEFAULT_ARTIFACT = Path("backend/tests/fixtures/tabular_entity_copy_ab.json")
FIXED_NOW = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)


def _inputs() -> tuple[Any, Any, MappingValidation, Any, dict[str, Any], uuid.UUID]:
    project_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    datatable_id = uuid.UUID("00000000-0000-0000-0000-000000000002")
    mapping = SimpleNamespace(
        id=uuid.UUID("00000000-0000-0000-0000-000000000003"),
        project_id=project_id,
    )
    datatable = SimpleNamespace(
        id=datatable_id,
        display_name="Benchmark games",
        live_transaction_id=uuid.UUID("00000000-0000-0000-0000-000000000004"),
    )
    validation = MappingValidation(
        entity_type="game",
        identity_columns=["game_id"],
        name_column="name",
        property_mappings=[{"property": "score", "column": "score"}],
        relationship_mappings=[],
    )
    envelope = SimpleNamespace(
        tenant_id=uuid.UUID("00000000-0000-0000-0000-000000000005"),
        project_branch_id=None,
    )
    projection_values = {
        "projection_run_id": None,
        "source_asset_kind": None,
        "source_asset_id": None,
        "source_materialization_id": None,
        "source_locator": None,
        "output_locator": None,
        "projector_id": None,
        "write_scope": None,
        "confidence": None,
        "review_status": "accepted",
    }
    return mapping, datatable, validation, envelope, projection_values, datatable_id


def _properties(index: int, *, fallback: bool) -> dict[str, Any]:
    if fallback:
        return {
            "score": index,
            "metadata": {"source": "archive", "active": True},
            "tags": ["game", str(index % 5)],
        }
    return {"score": index, "metadata": {"source": "native"}}


def _checksum(values: list[dict[str, Any]]) -> str:
    encoded = json.dumps(values, default=str, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _measure(
    count: int,
    *,
    fallback: bool,
    iterations: int,
) -> dict[str, Any]:
    mapping, datatable, validation, envelope, projection_values, _ = _inputs()
    properties = [_properties(index, fallback=fallback) for index in range(count)]
    entity_ids = [uuid.UUID(int=index + 1) for index in range(count)]

    legacy_entity_allocations = 0

    def legacy() -> list[dict[str, Any]]:
        nonlocal legacy_entity_allocations
        legacy_entity_allocations += count
        return [
            entities.tabular_entity_value(
                entities.new_tabular_entity(
                    mapping=mapping,
                    datatable=datatable,
                    validation=validation,
                    canonical_name=f"Game {index}",
                    properties=properties[index],
                    projection_envelope=envelope,
                    projection_column_values=projection_values,
                    entity_id=entity_ids[index],
                )
            )
            for index in range(count)
        ]

    def direct() -> list[dict[str, Any]]:
        return [
            entities.new_tabular_entity_values(
                mapping=mapping,
                datatable=datatable,
                validation=validation,
                canonical_name=f"Game {index}",
                properties=properties[index],
                projection_envelope=envelope,
                projection_column_values=projection_values,
                entity_id=entity_ids[index],
            )
            for index in range(count)
        ]

    old_values = legacy()
    new_values = direct()
    old_checksum = _checksum(old_values)
    new_checksum = _checksum(new_values)
    if old_checksum != new_checksum:
        raise AssertionError("legacy and direct Entity COPY checksums differ")
    del old_values, new_values

    def timed(operation: Callable[[], list[dict[str, Any]]]) -> tuple[float, int]:
        gc.collect()
        tracemalloc.start()
        started = time.perf_counter()
        values = operation()
        elapsed = time.perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        del values
        return elapsed, peak

    old_measurements = [timed(legacy) for _ in range(iterations)]
    new_measurements = [timed(direct) for _ in range(iterations)]
    old_seconds = min(value[0] for value in old_measurements)
    new_seconds = min(value[0] for value in new_measurements)
    old_peak = min(value[1] for value in old_measurements)
    new_peak = min(value[1] for value in new_measurements)
    return {
        "legacy_checksum": old_checksum,
        "direct_checksum": new_checksum,
        "checksum_equal": True,
        "legacy_seconds": old_seconds,
        "direct_seconds": new_seconds,
        "direct_to_legacy_ratio": new_seconds / old_seconds,
        "legacy_peak_traced_bytes": old_peak,
        "direct_peak_traced_bytes": new_peak,
        "direct_peak_to_legacy_ratio": new_peak / old_peak,
        "legacy_entity_model_allocations": legacy_entity_allocations,
        "direct_entity_model_allocations": 0,
    }


def run_benchmark(*, rows: int, iterations: int) -> dict[str, Any]:
    original_utcnow = entities.utcnow
    entities.utcnow = lambda: FIXED_NOW
    try:
        cases = {
            "native": _measure(rows, fallback=False, iterations=iterations),
            "fallback": _measure(rows, fallback=True, iterations=iterations),
        }
    finally:
        entities.utcnow = original_utcnow
    return {
        "contract": {
            "legacy": "Entity.model_construct followed by tabular_entity_value",
            "direct": "new_tabular_entity_values dictionary passed to COPY",
            "checksum": "sha256(canonical-json-COPY-values)",
            "fixed_utcnow": FIXED_NOW.isoformat(),
        },
        "config": {"rows": rows, "iterations": iterations},
        "cases": cases,
    }


def _verify_against_artifact(result: dict[str, Any], artifact: dict[str, Any]) -> None:
    for name, expected in artifact["cases"].items():
        actual = result["cases"][name]
        for key in (
            "legacy_checksum",
            "direct_checksum",
            "checksum_equal",
            "legacy_entity_model_allocations",
            "direct_entity_model_allocations",
        ):
            if actual[key] != expected[key]:
                raise AssertionError(f"{name} {key} differs from checked-in artifact")
        thresholds = artifact["thresholds"][name]
        if actual["direct_to_legacy_ratio"] > thresholds["max_wall_ratio"]:
            raise AssertionError(f"{name} direct wall ratio exceeds threshold")
        if actual["direct_peak_to_legacy_ratio"] > thresholds["max_peak_ratio"]:
            raise AssertionError(f"{name} direct allocation ratio exceeds threshold")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=20_000)
    parser.add_argument("--iterations", type=int, default=5)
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
