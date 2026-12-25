"""Benchmark the bounded compiled-row preparation path on production shapes.

This measures the CPU work before persistence for narrow, statistics-shaped wide, and
archive/fallback rows. It compares the old row-at-a-time product construction
with the windowed prepared batch and records deterministic output checksums so
timing results never stand in for semantic parity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _json_safe,
)
from backend.modules.ontology.tabular_mapping.materialization.compiled_rows import (
    CompiledRowPlan,
    PreparedCompiledRow,
    prepare_compiled_row_batch,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key_with_datatable_prefix,
)
from backend.modules.ontology.tabular_mapping.materialization.row_values import (
    mapped_property_value,
)
from backend.modules.ontology.tabular_mapping.validation.fields import _render_canonical_name

DEFAULT_ARTIFACT = Path("backend/tests/fixtures/tabular_row_compiler_batch.json")
_DATATABLE_ID = uuid.UUID("00000000-0000-0000-0000-000000000020")


def _rows(count: int, *, width: int, fallback: bool) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for index in range(count):
        row: dict[str, Any] = {
            "game_id": f"G{index:08d}",
            "name": f"Game {index:08d}",
        }
        for column in range(width):
            row[f"stat_{column:02d}"] = (
                Decimal(index * 7 + column) / Decimal("10") if fallback else index * 7 + column
            )
        if fallback:
            row["observed_at"] = datetime(2026, 9, 3, 12, index % 60)
            row["payload"] = '{"source":"archive"}'
        result.append(row)
    return result


def _validation(width: int, *, fallback: bool) -> MappingValidation:
    properties = [
        {
            "property": f"stat_{column:02d}",
            "column": f"stat_{column:02d}",
            "type": "number",
        }
        for column in range(width)
    ]
    if fallback:
        properties.append({"property": "payload", "column": "payload", "type": "json"})
    return MappingValidation(
        entity_type="basketball_game",
        identity_columns=["game_id"],
        name_column="name",
        name_template="{name} / {game_id}",
        name_template_tokens=("name", "game_id"),
        property_mappings=properties,
        relationship_mappings=[],
    )


def _prefix() -> str:
    return '{"datatable_id":"' + str(_DATATABLE_ID) + '","identity":'


def _legacy_row(
    row: dict[str, Any], columns: list[str], validation: MappingValidation
) -> dict[str, Any]:
    identities = _identity_values(row, validation.identity_columns)
    properties: dict[str, Any] = {}
    for item in validation.property_mappings:
        value = row.get(item["column"])
        if value not in (None, ""):
            properties[item["property"]] = mapped_property_value(value, item)
    return {
        "source_row": {column: _json_safe(row.get(column)) for column in columns},
        "identity": identities,
        "row_key": _row_key_with_datatable_prefix(_prefix(), identities),
        "canonical_name": _render_canonical_name(
            row=row,
            identities=identities,
            name_template=validation.name_template,
            name_column=validation.name_column,
            name_template_tokens=validation.name_template_tokens,
            name_template_parts=("", "name", " / ", "game_id", ""),
        ),
        "properties": properties,
    }


def _prepared_rows(
    rows: list[dict[str, Any]],
    *,
    validation: MappingValidation,
    columns: list[str],
    native: bool,
    batch_size: int,
) -> list[dict[str, Any]]:
    plan = CompiledRowPlan.for_validation(validation)
    output: list[dict[str, Any]] = []
    for start in range(0, len(rows), batch_size):
        prepared = prepare_compiled_row_batch(
            rows[start : start + batch_size],
            validation=validation,
            source_column_names=columns,
            row_key_prefix=_prefix(),
            native_source_rows=native,
            name_template_parts=("", "name", " / ", "game_id", ""),
            plan=plan,
        )
        for item in prepared.values():
            if not isinstance(item, PreparedCompiledRow):
                raise AssertionError(f"unexpected preparation error: {item.error}")
            output.append(
                {
                    "source_row": item.source_row,
                    "identity": item.identities,
                    "row_key": item.row_key,
                    "canonical_name": item.canonical_name,
                    "properties": item.properties,
                }
            )
    return output


def _native_aliases(
    rows: list[dict[str, Any]],
    *,
    validation: MappingValidation,
    columns: list[str],
    batch_size: int,
) -> bool:
    plan = CompiledRowPlan.for_validation(validation)
    for start in range(0, len(rows), batch_size):
        prepared = prepare_compiled_row_batch(
            rows[start : start + batch_size],
            validation=validation,
            source_column_names=columns,
            row_key_prefix=_prefix(),
            native_source_rows=True,
            name_template_parts=("", "name", " / ", "game_id", ""),
            plan=plan,
        )
        for offset, item in prepared.items():
            if (
                not isinstance(item, PreparedCompiledRow)
                or item.source_row is not rows[start + offset]
            ):
                return False
    return True


def _checksum(rows: list[dict[str, Any]]) -> str:
    encoded = json.dumps(rows, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


def run_benchmark(*, rows: int, batch_size: int, iterations: int) -> dict[str, Any]:
    cases = (
        ("narrow", 4, False),
        ("wide_production", 74, False),
        ("archive_fallback", 6, True),
    )
    result: dict[str, Any] = {
        "config": {"rows": rows, "batch_size": batch_size, "iterations": iterations},
        "cases": {},
    }
    for name, width, fallback in cases:
        source = _rows(rows, width=width, fallback=fallback)
        columns = list(source[0])
        validation = _validation(width, fallback=fallback)
        expected = [_legacy_row(row, columns, validation) for row in source]
        native = not fallback
        prepared = _prepared_rows(
            source,
            validation=validation,
            columns=columns,
            native=native,
            batch_size=batch_size,
        )
        if _checksum(expected) != _checksum(prepared):
            raise AssertionError(f"{name}: prepared output differs from legacy output")
        legacy_times: list[float] = []
        prepared_times: list[float] = []
        for _ in range(iterations):
            started = time.perf_counter()
            [_legacy_row(row, columns, validation) for row in source]
            legacy_times.append(time.perf_counter() - started)
            started = time.perf_counter()
            _prepared_rows(
                source,
                validation=validation,
                columns=columns,
                native=native,
                batch_size=batch_size,
            )
            prepared_times.append(time.perf_counter() - started)
        result["cases"][name] = {
            "legacy_checksum": _checksum(expected),
            "prepared_checksum": _checksum(prepared),
            "checksum_equal": True,
            "native_source_aliases": _native_aliases(
                source,
                validation=validation,
                columns=columns,
                batch_size=batch_size,
            )
            if native
            else False,
            "legacy_seconds": min(legacy_times),
            "prepared_seconds": min(prepared_times),
            "prepared_to_legacy_ratio": min(prepared_times) / min(legacy_times),
        }
    return result


def _verify_against_artifact(result: dict[str, Any], artifact: dict[str, Any]) -> None:
    for name, expected in artifact["cases"].items():
        actual = result["cases"][name]
        for key in (
            "legacy_checksum",
            "prepared_checksum",
            "checksum_equal",
            "native_source_aliases",
        ):
            if actual[key] != expected[key]:
                raise AssertionError(f"{name} {key} differs from checked-in artifact")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=2_000)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--artifact", type=Path, default=DEFAULT_ARTIFACT)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    if min(args.rows, args.batch_size, args.iterations) < 1:
        parser.error("--rows, --batch-size, and --iterations must be positive")
    result = run_benchmark(rows=args.rows, batch_size=args.batch_size, iterations=args.iterations)
    if args.verify:
        _verify_against_artifact(result, json.loads(args.artifact.read_text()))
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
