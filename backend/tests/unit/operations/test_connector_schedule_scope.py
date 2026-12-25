"""Starts that follow a connection, and legacy-labelled schedules, start at its steps."""

from types import SimpleNamespace

import pytest

from backend.modules.managed_pipelines.dispatch.trigger_helpers import _trigger_start_node_keys


@pytest.mark.parametrize(
    "kind", ["interval", "cron", "stream", "connector_completion", "connector_event"]
)
def test_connector_scope_excludes_independent_roots(kind):
    nodes = [
        SimpleNamespace(node_key="games", config={"connector_id": "games-source"}),
        SimpleNamespace(node_key="teams", config={"connector_id": "teams-source"}),
    ]
    session = SimpleNamespace(scalars=lambda statement: SimpleNamespace(all=lambda: nodes))
    trigger = SimpleNamespace(
        trigger_type=kind, definition_id="definition", config={"connector_id": "games-source"}
    )
    assert _trigger_start_node_keys(session, trigger) == ["games"]


def test_explicit_scope_wins_over_inferred_connector_scope():
    trigger = SimpleNamespace(
        trigger_type="interval",
        config={"connector_id": "games-source", "start_node_keys": ["custom"]},
    )
    assert _trigger_start_node_keys(None, trigger) == ["custom"]
    trigger.config = {"connector_id": "games-source", "target_node_keys": ["report"]}
    assert _trigger_start_node_keys(None, trigger) == []
