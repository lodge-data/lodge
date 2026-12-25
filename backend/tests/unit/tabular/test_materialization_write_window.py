"""The committed row window is sized by its measured cost, not a fixed row count."""

from __future__ import annotations

import pytest

from backend.modules.ontology.tabular_mapping.materialization import write_window
from backend.modules.ontology.tabular_mapping.materialization.write_window import (
    FIRST_WINDOW_ROWS,
    WINDOW_ITEM_BUDGET,
    WriteWindow,
    persisting_window,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(write_window, "perf_counter", fake)
    return fake


class _Result:
    def __init__(self, items: int) -> None:
        self.items = items

    def pending_write_item_count(self) -> int:
        return self.items


def test_first_window_is_small_and_capped_by_the_caller() -> None:
    assert WriteWindow(max_rows=10_000).open() == FIRST_WINDOW_ROWS
    assert WriteWindow(max_rows=2).open() == 2


def test_slow_window_shrinks_to_the_time_target(clock: _Clock) -> None:
    window = WriteWindow(max_rows=10_000)
    rows = window.open()
    clock.now += 120.0  # 1,000 rows took four times the 30 s target
    window.committed(rows=rows, items=1)
    assert window.open() == 250


def test_output_heavy_window_shrinks_to_the_item_budget(clock: _Clock) -> None:
    window = WriteWindow(max_rows=10_000)
    rows = window.open()
    clock.now += 1.0
    window.committed(rows=rows, items=rows * 40)
    assert window.open() == WINDOW_ITEM_BUDGET // 40


def test_fast_window_grows_at_most_fourfold_up_to_the_cap(clock: _Clock) -> None:
    window = WriteWindow(max_rows=10_000)
    sizes = []
    for _ in range(3):
        rows = window.open()
        sizes.append(rows)
        clock.now += 0.01
        window.committed(rows=rows, items=rows)
    assert sizes == [1_000, 4_000, 10_000]


def test_one_row_with_unbounded_fanout_still_makes_progress(clock: _Clock) -> None:
    window = WriteWindow(max_rows=10_000)
    window.open()
    clock.now += 600.0
    window.committed(rows=1, items=10 * WINDOW_ITEM_BUDGET)
    assert window.open() == 1


def test_drain_measures_items_before_the_drain_clears_them(clock: _Clock) -> None:
    window = WriteWindow(max_rows=10_000)
    rows = window.open()
    result = _Result(items=rows * 100)
    drained: list[_Result] = []

    def drain(value: _Result) -> None:
        drained.append(value)
        value.items = 0

    window.drain(drain, result, rows=rows)  # type: ignore[arg-type]
    assert drained == [result]
    assert window.open() == WINDOW_ITEM_BUDGET // 100


def test_only_persisting_callers_get_a_window() -> None:
    assert persisting_window(10, None) is None
    assert persisting_window(None, lambda _result: None) is None
    window = persisting_window(10, lambda _result: None)
    assert window is not None and window.max_rows == 10
    with pytest.raises(ValueError):
        WriteWindow(max_rows=0)
