"""Main-visible goldens of the merge on the layered-merge fixtures.

Each golden (``golden/layered_merge_*_state.json``) is the Main-visible state
(``main_visible_state``) the merge produces on a fixture. Regenerate one only
for an intended change of merge semantics:
``LODGE_UPDATE_MAIN_STATE_GOLDEN=1 pytest <test file>``.

The goldens were first recorded from the relabel merge; the layered merge
reproduced them except where it is meant to differ: a fact a branch writes on
an untouched Main row is promoted (D1), and in a unique-keyed table it replaces
Main's value instead of standing beside it (I2).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

GOLDENS = Path(__file__).parent / "golden"


def layered_golden(name: str, state: dict[str, Any] | None = None) -> dict[str, Any]:
    """The merge's golden ``name``; records ``state`` when asked to."""

    path = GOLDENS / name
    if state is not None and os.environ.get("LODGE_UPDATE_MAIN_STATE_GOLDEN") == "1":
        path.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")
    return json.loads(path.read_text())


__all__ = ["GOLDENS", "layered_golden"]
