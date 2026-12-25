"""The row loop's named parts sum to its wall time, each drain counted once."""

from __future__ import annotations

import ast
import time
from pathlib import Path

from backend.core.observability.materialization_stage_contract import ALLOWED_STAGES
from backend.modules.ontology.tabular_mapping.materialization import rows
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
from backend.modules.ontology.tabular_mapping.materialization.row_loop_timing import (
    PARTS,
    STAGE_PREFIX,
    RowLoopClock,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows


def test_a_drain_inside_a_part_is_recorded_once() -> None:
    timings = StageTimings()
    clock = RowLoopClock(timings)
    drain = clock.timed_drain(lambda _result: time.sleep(0.05))
    assert drain is not None
    started = time.perf_counter()
    with clock.part("rows"):
        time.sleep(0.02)
        drain(MaterializedRows())
    with clock.part("release_window"):
        drain(MaterializedRows())
    elapsed = time.perf_counter() - started

    assert timings[STAGE_PREFIX + "drain"] >= 0.1
    assert 0.02 <= timings[STAGE_PREFIX + "rows"] < 0.05
    assert timings[STAGE_PREFIX + "release_window"] < 0.02
    recorded = sum(timings[STAGE_PREFIX + part] for part in ("rows", "release_window", "drain"))
    assert abs(recorded - elapsed) < 0.01


def test_every_part_the_loop_records_is_exported() -> None:
    source = Path(rows.__file__).read_text()
    used = {
        node.args[0].value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"part", "stop"}
        and node.args
        and isinstance(node.args[0], ast.Constant)
    }
    assert used
    assert used <= set(PARTS)
    assert {STAGE_PREFIX + part for part in PARTS} <= ALLOWED_STAGES


def test_without_timings_the_clock_records_nothing() -> None:
    clock = RowLoopClock(None)
    with clock.part("rows"):
        pass
    assert clock.timed_drain(None) is None
