"""Bounded and context-local property write measurements."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.modules.ontology.property_values.write_metrics import (
    PropertyWriteMetrics,
    property_write_operation,
)


def test_restore_retains_only_fixed_finite_numeric_counters() -> None:
    metrics = PropertyWriteMetrics()
    metrics.load(
        {
            "private_property": {"calls": 100},
            "upsert": {
                "calls": 2,
                "db_seconds": float("nan"),
                "statement_rows": 3,
                "committed_rows": True,
                "raw_value": "private",
                "failed_calls": -1,
            },
        }
    )
    assert metrics.payload() == {"upsert": {"calls": 2, "statement_rows": 3}}
    with pytest.raises(ValueError, match="category"):
        with property_write_operation("private_property"):
            pass


def test_capture_does_not_leak_to_next_worker_or_other_thread() -> None:
    metrics = PropertyWriteMetrics()

    def write() -> None:
        with property_write_operation("upsert") as operation:
            operation.rows = 1

    with metrics.capture():
        write()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(write).result()
    metrics.committed()
    write()
    assert metrics.payload()["upsert"]["calls"] == 1
    assert metrics.payload()["upsert"]["committed_rows"] == 1
