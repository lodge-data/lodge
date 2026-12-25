"""A copy that drops a template's connector steps keeps each trigger's work that is left.

The pipeline under test: ``sync`` (a connector step, dropped) feeds ``clean``,
which feeds ``score``. ``report`` runs on its own.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from backend.modules.projects.definition_copy.trigger_scope import scoped_triggers

pytestmark = pytest.mark.unit

_DAILY = {"schedule": "0 9 * * *", "timezone": "UTC"}
_NODES = [
    SimpleNamespace(node_key="sync", dependencies=[], config={"connector_id": "conn-1"}),
    SimpleNamespace(node_key="clean", dependencies=[{"node_key": "sync"}], config={}),
    SimpleNamespace(node_key="score", dependencies=[{"node_key": "clean"}], config={}),
    SimpleNamespace(node_key="report", dependencies=[], config={}),
]


def _copied(*configs: dict[str, Any] | None, dropped: set[str] | None = None) -> list[Any]:
    triggers = [SimpleNamespace(trigger_key=f"t{i}", config=c) for i, c in enumerate(configs)]
    kept = scoped_triggers(triggers, _NODES, {"sync"} if dropped is None else dropped)  # type: ignore[arg-type]
    return [(trigger.trigger_key, config) for trigger, config in kept]


def test_a_target_scope_keeps_only_its_kept_steps() -> None:
    template = {**_DAILY, "target_node_keys": ["sync", "score"]}

    assert _copied(template) == [("t0", {**_DAILY, "target_node_keys": ["score"]})]
    # The template's own trigger is not changed.
    assert template["target_node_keys"] == ["sync", "score"]


def test_a_target_scope_of_only_dropped_steps_has_nothing_left_to_run() -> None:
    assert _copied({**_DAILY, "target_node_keys": ["sync"]}) == []


def test_a_start_at_a_dropped_step_starts_at_the_steps_after_it() -> None:
    copied = _copied({**_DAILY, "start_node_keys": ["sync", "report"]})

    assert copied == [("t0", {**_DAILY, "start_node_keys": ["clean", "report"]})]


def test_a_start_at_a_dropped_step_with_nothing_after_it_has_nothing_left_to_run() -> None:
    nodes_after_nothing = {**_DAILY, "start_node_keys": ["sync"]}

    assert _copied(nodes_after_nothing, dropped={"sync", "clean", "score"}) == []


def test_a_schedule_labelled_with_a_dropped_connection_starts_after_its_sync() -> None:
    copied = _copied({**_DAILY, "connector_id": "conn-1"})

    assert copied == [("t0", {**_DAILY, "start_node_keys": ["clean"]})]


def test_unscoped_and_unconfigured_triggers_and_a_copy_that_dropped_nothing_are_unchanged() -> None:
    scoped = {**_DAILY, "target_node_keys": ["sync"]}

    assert _copied(_DAILY, None, {**_DAILY, "connector_id": "elsewhere"}) == [
        ("t0", _DAILY),
        ("t1", None),
        ("t2", {**_DAILY, "connector_id": "elsewhere"}),
    ]
    assert _copied(scoped, dropped=set()) == [("t0", scoped)]
