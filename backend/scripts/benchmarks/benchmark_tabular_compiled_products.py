"""Benchmark compiled contribution values and relationship fanout.

This is a production-shaped 100k-row check for the identifier-claim branch.
The old contribution path allocates an ``EntityTabularContribution`` model
before serializing it; the compiled path keeps the validated COPY dictionary.
The relationship side is measured at four observations per row, where the
bundled compiler already uses dictionaries and must not regress to ORM edges.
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
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping.materialization import (
    relationship_buffers,
    relationship_bundles,
)

DEFAULT_ARTIFACT = Path("backend/tests/fixtures/tabular_compiled_products.json")
FIXED_NOW = datetime(2026, 9, 3, 12, 0, tzinfo=timezone.utc)
FANOUT = 4
_MAXRSS_TO_MB = 1 / (1024 * 1024) if sys.platform == "darwin" else 1 / 1024


def _projection_values() -> dict[str, Any]:
    return {
        "projection_run_id": uuid.UUID("00000000-0000-0000-0000-000000000010"),
        "source_asset_kind": "datatable",
        "source_asset_id": uuid.UUID("00000000-0000-0000-0000-000000000011"),
        "source_materialization_id": None,
        "source_locator": {"table": "games"},
        "output_locator": {"properties": ["canonical_name", "score"]},
        "projector_id": "tabular:benchmark",
        "write_scope": "tabular:benchmark",
        "confidence": 1.0,
        "review_status": "accepted",
    }


def _contribution_kwargs(index: int, projection_values: dict[str, Any]) -> dict[str, Any]:
    return {
        "tenant_id": uuid.UUID("00000000-0000-0000-0000-000000000020"),
        "project_id": uuid.UUID("00000000-0000-0000-0000-000000000021"),
        "datatable_id": uuid.UUID("00000000-0000-0000-0000-000000000022"),
        "mapping_id": uuid.UUID("00000000-0000-0000-0000-000000000023"),
        "materialization_run_id": uuid.UUID("00000000-0000-0000-0000-000000000024"),
        "entity_id": uuid.UUID(int=index + 1),
        "source_transaction_id": None,
        "row_key": hashlib.sha256(str(index).encode()).hexdigest(),
        "source_columns": {"game_id": index, "season": index % 8},
        "identity_values": {"game_id": index, "season": index % 8},
        "projection_envelope": SimpleNamespace(project_branch_id=None),
        "output_properties": (),
        "contribution_id": uuid.UUID(int=index + 100_000),
        "projection_column_values": projection_values,
    }


def _checksum(values: list[dict[str, Any]]) -> str:
    encoded = json.dumps(values, default=str, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _measure_contributions(rows: int) -> dict[str, Any]:
    projection_values = _projection_values()
    legacy_allocations = 0

    def legacy() -> list[dict[str, Any]]:
        nonlocal legacy_allocations
        output: list[EntityTabularContribution] = []
        for index in range(rows):
            values = relationship_buffers.entity_tabular_entity_contribution_value(
                **_contribution_kwargs(index, projection_values)
            )
            output.append(EntityTabularContribution.model_construct(**values))
            legacy_allocations += 1
        return [relationship_buffers.entity_tabular_contribution_value(value) for value in output]

    def direct() -> list[dict[str, Any]]:
        return [
            relationship_buffers.entity_tabular_entity_contribution_value(
                **_contribution_kwargs(index, projection_values)
            )
            for index in range(rows)
        ]

    old_values = legacy()
    direct_values = direct()
    old_checksum = _checksum(old_values)
    direct_checksum = _checksum(direct_values)
    if old_checksum != direct_checksum:
        raise AssertionError("legacy and direct contribution checksums differ")
    del old_values, direct_values

    def timed(operation: Callable[[], list[dict[str, Any]]]) -> tuple[float, float, int]:
        gc.collect()
        tracemalloc.start()
        started_wall = time.perf_counter()
        started_cpu = time.process_time()
        values = operation()
        wall = time.perf_counter() - started_wall
        cpu = time.process_time() - started_cpu
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        del values
        return wall, cpu, peak

    legacy_measurements = [timed(legacy) for _ in range(2)]
    direct_measurements = [timed(direct) for _ in range(2)]
    legacy_wall, legacy_cpu, legacy_peak = min(legacy_measurements)
    direct_wall, direct_cpu, direct_peak = min(direct_measurements)
    return {
        "legacy_checksum": old_checksum,
        "direct_checksum": direct_checksum,
        "checksum_equal": True,
        "legacy_entity_model_allocations": legacy_allocations,
        "direct_entity_model_allocations": 0,
        "legacy_wall_seconds": legacy_wall,
        "direct_wall_seconds": direct_wall,
        "direct_to_legacy_wall_ratio": direct_wall / legacy_wall,
        "legacy_process_cpu_seconds": legacy_cpu,
        "direct_process_cpu_seconds": direct_cpu,
        "direct_to_legacy_cpu_ratio": direct_cpu / legacy_cpu,
        "legacy_peak_traced_bytes": legacy_peak,
        "direct_peak_traced_bytes": direct_peak,
        "direct_to_legacy_peak_ratio": direct_peak / legacy_peak,
    }


def _measure_relationship_fanout(rows: int) -> dict[str, Any]:
    project_id = uuid.UUID("00000000-0000-0000-0000-000000000021")
    mapping_id = uuid.UUID("00000000-0000-0000-0000-000000000023")
    source_id = uuid.UUID("00000000-0000-0000-0000-000000000024")
    envelope = SimpleNamespace(
        tenant_id=None,
        project_branch_id=None,
        run_id=uuid.UUID("00000000-0000-0000-0000-000000000025"),
    )
    relationship_bundles.utcnow = lambda: FIXED_NOW
    started_wall = time.perf_counter()
    started_cpu = time.process_time()
    digest = hashlib.sha256()
    for index in range(rows):
        row_key = hashlib.sha256(str(index).encode()).hexdigest()
        bundle = relationship_bundles.new_relationship_bundle_value(
            tenant_id=None,
            project_id=project_id,
            project_branch_id=None,
            mapping_id=mapping_id,
            projection_run_id=envelope.run_id,
            relationship_projection_run_id=envelope.run_id,
            source_entity_id=source_id,
            row_key=row_key,
        )
        for fanout_index in range(FANOUT):
            target_id = uuid.UUID(int=rows + index * FANOUT + fanout_index + 1)
            relationship_id = relationship_bundles.stable_bundled_relationship_id(
                tenant_id=None,
                project_id=project_id,
                project_branch_id=None,
                from_entity_id=source_id,
                to_entity_id=target_id,
                relationship_type="member_of",
            )
            evidence_id, _ = relationship_bundles.bundled_relationship_evidence_identity(
                relationship_id=relationship_id,
                mapping_id=mapping_id,
                row_key=row_key,
                source_columns=("team_id",),
            )
            relationship_bundles.append_relationship_bundle_observation(
                bundle,
                relationship_id=relationship_id,
                target_entity_id=target_id,
                evidence_id=evidence_id,
                mapping_ordinal=fanout_index,
                valid_from=None,
                valid_to=None,
            )
        digest.update(json.dumps(bundle, default=str, sort_keys=True).encode())
    return {
        "rows": rows,
        "fanout": FANOUT,
        "relationship_observations": rows * FANOUT,
        "checksum": digest.hexdigest(),
        "wall_seconds": time.perf_counter() - started_wall,
        "process_cpu_seconds": time.process_time() - started_cpu,
        "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * _MAXRSS_TO_MB,
        "relationship_model_allocations": 0,
    }


def run_benchmark(*, rows: int) -> dict[str, Any]:
    original_utcnow = relationship_buffers.utcnow
    original_bundle_utcnow = relationship_bundles.utcnow
    relationship_buffers.utcnow = lambda: FIXED_NOW
    relationship_bundles.utcnow = lambda: FIXED_NOW
    try:
        contributions = _measure_contributions(rows)
        relationships = _measure_relationship_fanout(rows)
    finally:
        relationship_buffers.utcnow = original_utcnow
        relationship_bundles.utcnow = original_bundle_utcnow
    return {
        "config": {"rows": rows, "fanout": FANOUT, "contribution_iterations": 2},
        "contributions": contributions,
        "relationships": relationships,
    }


def _verify_against_artifact(result: dict[str, Any], artifact: dict[str, Any]) -> None:
    actual = result["contributions"]
    expected = artifact["contributions"]
    for key in (
        "legacy_checksum",
        "direct_checksum",
        "checksum_equal",
        "legacy_entity_model_allocations",
        "direct_entity_model_allocations",
    ):
        if actual[key] != expected[key]:
            raise AssertionError(f"{key} differs from checked-in artifact")
    actual_relationships = result["relationships"]
    expected_relationships = artifact["relationships"]
    for key in (
        "rows",
        "fanout",
        "relationship_observations",
        "checksum",
        "relationship_model_allocations",
    ):
        if actual_relationships[key] != expected_relationships[key]:
            raise AssertionError(f"relationship {key} differs from checked-in artifact")
    thresholds = artifact["thresholds"]
    if actual["direct_to_legacy_wall_ratio"] > thresholds["max_wall_ratio"]:
        raise AssertionError("direct contribution wall ratio exceeds threshold")
    if actual["direct_to_legacy_cpu_ratio"] > thresholds["max_cpu_ratio"]:
        raise AssertionError("direct contribution CPU ratio exceeds threshold")
    if actual["direct_to_legacy_peak_ratio"] > thresholds["max_peak_ratio"]:
        raise AssertionError("direct contribution allocation ratio exceeds threshold")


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
