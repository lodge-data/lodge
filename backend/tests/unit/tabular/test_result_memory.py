"""A result too large for the server's free memory is refused, not killed."""

from __future__ import annotations

import pyarrow as pa
import pytest

from backend.core.middleware.memory_pressure import MemoryReading
from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.sql import result_memory

_MB = 1024 * 1024


def _result(megabytes: int) -> pa.Table:
    return pa.table({"n": pa.nulls(megabytes * _MB // 8, pa.int64())})


def _free(monkeypatch: pytest.MonkeyPatch, megabytes: int | None) -> None:
    reading = (
        None
        if megabytes is None
        else MemoryReading(working_set=(4000 - megabytes) * _MB, limit=4000 * _MB)
    )
    monkeypatch.setattr(result_memory, "read_cgroup_memory", lambda: reading)


def test_a_result_that_cannot_be_written_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    _free(monkeypatch, 450)
    with pytest.raises(TransformExecutionError, match="450 MB free. Nothing was written"):
        result_memory.check_room_for_result(_result(100))


@pytest.mark.parametrize(("size", "free"), [(100, 600), (10, 1), (100, None)])
def test_a_result_that_fits_or_is_small_proceeds(
    monkeypatch: pytest.MonkeyPatch, size: int, free: int | None
) -> None:
    _free(monkeypatch, free)
    result_memory.check_room_for_result(_result(size))
