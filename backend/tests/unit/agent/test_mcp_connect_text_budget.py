"""The connect-time text an agent must not miss survives client truncation.

Claude clients keep the first 2,048 characters of a server's instructions. The
text was 4,050 characters with the data rules at the end, so a Claude agent
never saw them, and nothing in the surviving part pointed it at the app rules.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.api.mcp.protocol import (
    _DATA_RULES,
    CONNECT_TEXT_BUDGET,
    _credential_context,
    _instructions,
)


def _call(project_ids, granted_scopes):
    return SimpleNamespace(
        principal={"display_name": "A Person With A Long Display Name", "email": "a@b.c"},
        project_ids=project_ids,
        granted_scopes=granted_scopes,
    )


@pytest.mark.parametrize("project_ids", [None, ["aaaaaaaa-0000-4000-8000-000000000003"], []])
def test_the_app_and_data_rules_fit_inside_the_truncation_budget(project_ids) -> None:
    kept = _instructions(_call(project_ids, granted_scopes=[]))[:CONNECT_TEXT_BUDGET]
    assert "get_lodge_instructions" in kept
    assert "apps topic" in kept and "EmbeddedNetworkPane" in kept
    assert "lean reads with visible errors" in kept
    assert "learn topic has the video for where-to-start and how-to questions" in kept
    assert _DATA_RULES in kept


def test_missing_permissions_reach_the_agent_through_the_instructions_tool() -> None:
    context = _credential_context(_call(["p"], granted_scopes=[]))
    assert "This connection does not include:" in context
