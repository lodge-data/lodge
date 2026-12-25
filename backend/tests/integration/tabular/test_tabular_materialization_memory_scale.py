"""Opt-in memory regression benchmark for high-cardinality materialization."""

from __future__ import annotations

import os
import tracemalloc
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from time import perf_counter
from typing import Any

import pytest
from sqlmodel import Session, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.core.tables.storage.tiered_read import TieredRowStream
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping import schema_fingerprint

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LODGE_RUN_MATERIALIZATION_MEMORY_TEST") != "1",
        reason="set LODGE_RUN_MATERIALIZATION_MEMORY_TEST=1 for the memory benchmark",
    ),
]

_ROW_COUNT = int(os.environ.get("LODGE_MATERIALIZATION_BENCHMARK_ROWS", "8000"))
_PROPERTY_COUNT = int(os.environ.get("LODGE_MATERIALIZATION_BENCHMARK_PROPERTIES", "20"))
_MAX_TRACED_PEAK_BYTES = 340 * 1024 * 1024


def test_high_cardinality_materialization_has_a_bounded_write_peak(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="game",
            display_name="Game",
            properties=[],
        )
    )
    property_names = [f"property_{index}" for index in range(_PROPERTY_COUNT)]
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Materialization memory benchmark",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        source_path="test://materialization-memory",
        source_filename="materialization-memory.csv",
        columns=[
            {"name": "game_id", "type": "TEXT"},
            {"name": "game_name", "type": "TEXT"},
            *[{"name": name, "type": "TEXT"} for name in property_names],
        ],
        row_count=_ROW_COUNT,
    )
    db_session.add(table)
    db_session.commit()
    mapping_config = {
        "entity_type": "game",
        "display_name": "Game",
        "identity_columns": ["game_id"],
        "name_column": "game_name",
        "property_mappings": [{"property": name, "column": name} for name in property_names],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "row_per_entity",
    }
    if provenance_mode := os.environ.get("LODGE_MATERIALIZATION_BENCHMARK_PROVENANCE_MODE"):
        mapping_config["property_provenance_mode"] = provenance_mode
    if profile_mode := os.environ.get("LODGE_MATERIALIZATION_BENCHMARK_PROFILE_MODE"):
        mapping_config["profile_consolidation_mode"] = profile_mode
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Materialization memory benchmark mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=mapping_config,
    )
    db_session.add(mapping)
    db_session.commit()
    def benchmark_row(row_index: int) -> dict[str, Any]:
        return {
            "game_id": f"game-{row_index}",
            "game_name": f"Game {row_index}",
            **{name: f"{name}-value-{row_index}" for name in property_names},
        }

    @contextmanager
    def open_benchmark_stream(*_args: Any, **_kwargs: Any) -> Iterator[TieredRowStream]:
        def batches() -> Iterator[list[dict[str, Any]]]:
            for start in range(0, _ROW_COUNT, 500):
                yield [benchmark_row(index) for index in range(start, min(start + 500, _ROW_COUNT))]

        yield TieredRowStream(
            columns=["game_id", "game_name", *property_names],
            source="benchmark",
            row_count=_ROW_COUNT,
            iter_batches=batches,
        )

    monkeypatch.setattr(
        tabular_mapping,
        "open_row_stream",
        open_benchmark_stream,
    )

    trace_memory = os.environ.get("LODGE_MATERIALIZATION_TRACE_MEMORY", "1") == "1"
    if trace_memory:
        tracemalloc.start()
    started = perf_counter()
    try:
        run = tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=table.tenant_id,
            actor_id=None,
            allow_stale_schema=True,
            include_inferred_relationships=False,
        )
        peak_bytes = tracemalloc.get_traced_memory()[1] if trace_memory else 0
    finally:
        if trace_memory:
            tracemalloc.stop()

    assert run.status == "completed", run.failures
    assert run.entity_count == _ROW_COUNT
    assert not trace_memory or peak_bytes < _MAX_TRACED_PEAK_BYTES, (
        f"materialization peaked at {peak_bytes / 1024 / 1024:.1f} MiB; "
        "row-derived write buffers are no longer bounded"
    )
    projection = db_session.exec(
        select(OntologyProjectionRun)
        .where(OntologyProjectionRun.project_id == project.id)
        .order_by(OntologyProjectionRun.started_at.desc())
    ).first()
    assert projection is not None
    print(
        {
            "rows": _ROW_COUNT,
            "properties": _PROPERTY_COUNT,
            "elapsed_sec": round(perf_counter() - started, 3),
            "peak_mib": round(peak_bytes / 1024 / 1024, 1),
            "stage_timings_sec": (projection.metadata_json or {}).get(
                "tabular_materialization_stage_timings_sec"
            ),
        }
    )
