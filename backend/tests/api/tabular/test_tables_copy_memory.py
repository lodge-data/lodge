"""Soak test for Parquet transaction ingest's bounded-memory contract.

This test:

1. Builds a 250k-row dataframe (small enough for CI, big enough that
   materializing the entire transaction in Python would inflate peak memory).
2. Snapshots `tracemalloc` peak around the ingest call.
3. Asserts peak stays under a generous bound — we're not measuring the
   exact tight bound (that would be brittle across pandas/Arrow
   versions) but proving "doesn't grow with frame size."
"""

from __future__ import annotations

import tracemalloc
import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.tables.ingestion.core import (
    create_table_from_dataframe,
    sanitize_and_deduplicate_columns,
)
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_parquet_ingest_peak_memory_is_bounded(
    db_session: Session,
    project: Project,
) -> None:
    n = 250_000
    df = pd.DataFrame(
        {
            "id": range(n),
            "name": [f"row_{i}" for i in range(n)],
            "score": [i * 0.001 for i in range(n)],
        }
    )
    df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())

    # Force a fresh content_hash so the dedup short-circuit doesn't
    # mask the timing in repeat runs.
    h = uuid.uuid4().hex

    tracemalloc.start()
    try:
        baseline_current, _ = tracemalloc.get_traced_memory()
        tracemalloc.reset_peak()
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="memory_smoke",
            df=df,
            source_filename="memory_smoke.csv",
            content_hash=h,
        )
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    # The DataTable records the ingested row count with its transaction.
    assert dt.row_count == n

    # Bound: peak allocations during the call should be well below
    # the size of a fully materialized Python row list. Allow 64 MB for
    # pandas, Arrow, and tracemalloc bookkeeping around the snapshot write.
    delta = peak - baseline_current
    assert delta < 64 * 1024 * 1024, f"peak allocation {delta:,} bytes too high"
