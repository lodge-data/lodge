"""The in-app agent cannot write app source before reading how Lodge apps are built."""

from __future__ import annotations

import pytest

from backend.core.agent.app_workspace.building_guide import (
    building_guide,
    require_building_guide,
)
from backend.core.agent.app_workspace.building_rules import DATA_RULES, LAYOUT_RULES
from backend.core.agent.app_workspace.control_tool import READ_CHUNK_CHARS


def test_guide_carries_every_layout_and_data_rule_in_one_read() -> None:
    guide = building_guide()["guide"]
    assert all(rule in guide for rule in (*LAYOUT_RULES, *DATA_RULES))
    # One tool result shows it whole; a cut guide would hide its last sections.
    assert len(guide) < READ_CHUNK_CHARS


@pytest.mark.parametrize("key", [None, "", "00000000"])
def test_a_source_write_without_the_current_key_says_how_to_get_it(key: object) -> None:
    with pytest.raises(ValueError, match="action=read_building_guide"):
        require_building_guide(key)


def test_the_printed_key_admits_the_write() -> None:
    require_building_guide(building_guide()["guide_key"])
