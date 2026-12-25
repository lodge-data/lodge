"""Unit tests for ontology record-read and operation-run fast paths."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.modules.ontology.entity_ordering import order_requires_property_definitions
from backend.modules.ontology.entity_world_scope import world_only_predicate_sql
from backend.modules.ontology.identity_resolution import type_scope
from backend.modules.ontology.operations.external_task_verification_refresh import (
    verification_refresh_statuses,
)

pytestmark = pytest.mark.unit


def test_order_requires_property_definitions_distinguishes_builtin_vs_property() -> None:
    assert order_requires_property_definitions(None) is False
    assert order_requires_property_definitions("") is False
    assert order_requires_property_definitions("mention_count:desc") is False
    assert order_requires_property_definitions("name:asc") is False
    assert order_requires_property_definitions("updated_at:desc") is False
    assert order_requires_property_definitions("created_at:asc") is False
    assert order_requires_property_definitions("priority:desc") is True
    assert order_requires_property_definitions("due_date:asc") is True


def test_world_only_predicate_skips_type_lookup_when_requested_types_explicit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called = False

    def _fail_if_called(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("type graph should not be loaded for explicit requested_types")

    monkeypatch.setattr(
        "backend.modules.ontology.entity_world_scope.world_view_excluded_entity_types",
        _fail_if_called,
    )
    params: dict[str, object] = {}
    sql = world_only_predicate_sql(
        MagicMock(),
        tenant_id=None,
        project_id=uuid.uuid4(),
        world_only=True,
        requested_types=["outbox_item"],
        params=params,
    )
    assert sql == ""
    assert params == {}
    assert called is False


def test_world_view_excluded_entity_types_loads_type_graph_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def _fake_load(*args, **kwargs):
        nonlocal calls
        calls += 1
        return type_scope._ProjectTypeGraph(
            stratum_by_type={"person": "world", "task": "operational"},
            parent_by_type={"person": None, "task": None},
        )

    monkeypatch.setattr(type_scope, "_load_type_graph", _fake_load)
    excluded = type_scope.world_view_excluded_entity_types(
        MagicMock(), tenant_id=None, project_id=uuid.uuid4()
    )
    assert excluded == frozenset({"task"})
    assert calls == 1


def test_verification_refresh_statuses_skips_withheld_lookup_without_assessments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fail_withheld(*args, **kwargs):
        raise AssertionError("withheld_record_ids must not run when no run has an assessment")

    monkeypatch.setattr(
        "backend.modules.ontology.operations.protected_values.withheld_record_ids",
        _fail_withheld,
    )
    run = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), tenant_id=None, result={})
    assert verification_refresh_statuses(MagicMock(), [run], entities_by_id={}) == {}
