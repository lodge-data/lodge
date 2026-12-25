"""Make `cellsim` and the test helpers importable."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))


import pytest  # noqa: E402

from cell_helpers import DAY  # noqa: E402
from cellsim import WorkOrder  # noqa: E402


@pytest.fixture
def one_bracket_order() -> list[WorkOrder]:
    return [WorkOrder("WO-1", "bracket", 6, due_s=3 * DAY)]
