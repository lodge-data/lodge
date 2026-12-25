"""Opt-in memory benchmark for the identifier-claim preflight scan.

Run with:

    LODGE_RUN_IDENTITY_PREFLIGHT_MEMORY_BENCH=1 \
    LODGE_IDENTITY_PREFLIGHT_BENCH_ROWS=10000 \
    pytest backend/tests/integration/ontology/test_identity_resolution_preflight_memory.py -s
"""

from __future__ import annotations

import gc
import os
import tracemalloc
from collections.abc import Iterable
from time import perf_counter
from typing import Any, Callable

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.claims.claims import (
    backfill_identifier_claims_for_project,
)
from backend.modules.ontology.identity_resolution.claims.source_rows import (
    iter_entity_claim_sources,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LODGE_RUN_IDENTITY_PREFLIGHT_MEMORY_BENCH") != "1",
        reason="set LODGE_RUN_IDENTITY_PREFLIGHT_MEMORY_BENCH=1 for the memory benchmark",
    ),
]

_ROW_COUNT = int(os.environ.get("LODGE_IDENTITY_PREFLIGHT_BENCH_ROWS", "10000"))
_UNUSED_CONTEXT_BYTES = 8192


def _measure(rows: Iterable[Any]) -> tuple[int, float, int]:
    gc.collect()
    tracemalloc.start()
    started = perf_counter()
    try:
        count = sum(1 for _ in rows)
        peak_bytes = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return count, perf_counter() - started, peak_bytes


def _measure_action(action: Callable[[], int]) -> tuple[int, float, int]:
    gc.collect()
    tracemalloc.start()
    started = perf_counter()
    try:
        result = action()
        peak_bytes = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return result, perf_counter() - started, peak_bytes


def test_identifier_preflight_scan_omits_unused_entity_payload(
    db_session: Session,
    project: Project,
) -> None:
    db_session.execute(
        text(
            """
            INSERT INTO entities (
                id, created_at, updated_at, tenant_id, project_id, entity_type,
                canonical_name, aliases, properties, mention_count, source_documents,
                context_summary, review_status, project_branch_id
            )
            SELECT gen_random_uuid(), now(), now(), :tenant_id, :project_id, 'publication',
                   'Publication ' || source_row, ARRAY[]::varchar[],
                   jsonb_build_object('doi', '10.1000/' || source_row), 1,
                   ARRAY[]::varchar[], repeat('x', :context_bytes), 'accepted', NULL
            FROM generate_series(1, :row_count) AS source_row
            """
        ),
        {
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "context_bytes": _UNUSED_CONTEXT_BYTES,
            "row_count": _ROW_COUNT,
        },
    )
    db_session.flush()
    db_session.expire_all()

    legacy_rows = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.tenant_id) == project.tenant_id,
            col(Entity.archived_at).is_(None),
        )
    )
    legacy_count, legacy_elapsed, legacy_peak = _measure(legacy_rows)
    db_session.expunge_all()

    projected_count, projected_elapsed, projected_peak = _measure(
        iter_entity_claim_sources(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="publication",
        )
    )
    skipped_inserted, skipped_elapsed, skipped_peak = _measure_action(
        lambda: backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="basketball_game",
        )
    )
    inserted, backfill_elapsed, backfill_peak = _measure_action(
        lambda: backfill_identifier_claims_for_project(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="publication",
        )
    )

    assert legacy_count == projected_count == _ROW_COUNT
    assert skipped_inserted == 0
    assert inserted == _ROW_COUNT
    assert projected_peak < legacy_peak * 0.25, (
        f"projected scan peaked at {projected_peak / 1024 / 1024:.1f} MiB vs "
        f"legacy full-entity hydration {legacy_peak / 1024 / 1024:.1f} MiB"
    )
    print(
        {
            "rows": _ROW_COUNT,
            "unused_context_bytes_per_row": _UNUSED_CONTEXT_BYTES,
            "legacy_elapsed_sec": round(legacy_elapsed, 3),
            "legacy_peak_mib": round(legacy_peak / 1024 / 1024, 1),
            "projected_elapsed_sec": round(projected_elapsed, 3),
            "projected_peak_mib": round(projected_peak / 1024 / 1024, 1),
            "identifier_free_backfill_elapsed_sec": round(skipped_elapsed, 3),
            "identifier_free_backfill_peak_mib": round(skipped_peak / 1024 / 1024, 1),
            "full_backfill_elapsed_sec": round(backfill_elapsed, 3),
            "full_backfill_peak_mib": round(backfill_peak / 1024 / 1024, 1),
        }
    )
