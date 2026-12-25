"""Delayed drains keep the ordinary actor arguments and branch boundary."""

import uuid
from unittest.mock import MagicMock

import pytest

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.workers import asset_graph


@pytest.mark.parametrize("delayed", [False, True])
@pytest.mark.parametrize("branch_id", [None, uuid.uuid4()])
def test_drain_uses_broker_delay_without_changing_actor_arguments(monkeypatch, delayed, branch_id):
    actor = MagicMock()
    monkeypatch.setattr(asset_graph, "drain_asset_graph_queue", actor)
    target = str(branch_id) if branch_id else None
    with selected_branch_scope(branch_id):
        asset_graph.enqueue_asset_graph_drain(
            limit=7, project_branch_id=target, delay_ms=60_000 if delayed else 0
        )
    if delayed:
        actor.send_with_options.assert_called_once_with(args=(7, target), delay=60_000)
        actor.send.assert_not_called()
    else:
        actor.send.assert_called_once_with(7, target)
        actor.send_with_options.assert_not_called()


def test_delayed_drain_rejects_another_branch(monkeypatch):
    actor = MagicMock()
    monkeypatch.setattr(asset_graph, "drain_asset_graph_queue", actor)
    with selected_branch_scope(uuid.uuid4()), pytest.raises(ValueError, match="selected branch"):
        asset_graph.enqueue_asset_graph_drain(project_branch_id=str(uuid.uuid4()), delay_ms=1)
    actor.send_with_options.assert_not_called()
    actor.send.assert_not_called()


def test_drain_rejects_negative_delay_before_publishing(monkeypatch):
    actor = MagicMock()
    monkeypatch.setattr(asset_graph, "drain_asset_graph_queue", actor)
    with pytest.raises(ValueError, match="negative"):
        asset_graph.enqueue_asset_graph_drain(delay_ms=-1)
    actor.send_with_options.assert_not_called()
    actor.send.assert_not_called()
