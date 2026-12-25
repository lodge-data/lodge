"""Every app-building rule reaches both agents that write apps.

The rules live once in building_rules. Lodge's own app agent reads them from the
app capability and an MCP agent reads them from the apps topic and the default
instructions. A rule added to the module but wired into only one path is a rule
the other agent never sees, which is how external apps drifted to side panels,
hand-drawn charts, and nested scrolling panels.
"""

from __future__ import annotations

import pytest

from backend.api.mcp.guidance import default_instructions, topic_instructions
from backend.core.agent.app_workspace import building_rules
from backend.core.agent.workspace_capabilities.definitions.app import (
    APP_WORKSPACE_CAPABILITY,
)

RULES = {
    name: getattr(building_rules, name)
    for name in building_rules.__all__
    if isinstance(getattr(building_rules, name), str)
}


def _lodge_agent_text() -> str:
    return " ".join(
        (
            APP_WORKSPACE_CAPABILITY.query_guidance,
            APP_WORKSPACE_CAPABILITY.control_guidance,
            APP_WORKSPACE_CAPABILITY.completion_guidance,
        )
    )


@pytest.mark.parametrize("name", sorted(RULES))
def test_lodge_app_agent_reads_every_rule(name: str) -> None:
    assert RULES[name] in _lodge_agent_text()


@pytest.mark.parametrize("name", sorted(RULES))
def test_mcp_apps_topic_serves_every_rule(name: str) -> None:
    assert RULES[name] in topic_instructions("apps")


@pytest.mark.parametrize("name", sorted(RULES))
def test_mcp_default_instructions_serve_every_rule(name: str) -> None:
    assert RULES[name] in default_instructions()


def test_icons_are_encouraged_and_fake_ones_still_refused() -> None:
    text = _lodge_agent_text()
    assert "lucide-react" in text
    assert "Never use fake icons: no emoji, Unicode glyphs" in text


def test_map_selections_and_market_charts_use_governed_observations() -> None:
    for text in (_lodge_agent_text(), topic_instructions("apps"), default_instructions()):
        assert "getEntities([id], { includeAll: true })" in text
        assert "Ignore stale asynchronous responses" in text
        assert "actual observation dates, cadence, units and source" in text
        assert "Do not imply unobserved daily prices" in text


def test_conventions_no_longer_steer_toward_split_panes() -> None:
    assert "stable split" not in _lodge_agent_text()
