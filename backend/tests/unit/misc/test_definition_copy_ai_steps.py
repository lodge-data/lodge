"""Which pipeline steps need the customer's AI before a copied pipeline first runs."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.config import settings
from backend.modules.managed_pipelines.apply_mapping_runtime import is_apply_mapping_node
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.projects.definition_copy import (
    pipeline_uses_customer_ai,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("node_type", "config", "needs_ai"),
    [
        ("agent_run", {"agent_task_id": str(uuid.uuid4())}, True),
        ("agent_run", None, True),
        ("datatable_materialization", {"mode": "apply_mapping"}, True),
        ("datatable_materialization", {"mode": "reference"}, False),
        ("datatable_materialization", {"datatable_id": str(uuid.uuid4())}, False),
        ("datatable_materialization", None, False),
        ("web_enrich", {"provider": "exa", "query_template": "{name}"}, True),
        ("web_enrich", {"provider": " Exa ", "query_template": "{name}"}, True),
        ("web_enrich", {"provider": "ddgs", "query_template": "{name}"}, False),
        ("function_run", {"function_id": str(uuid.uuid4())}, False),
        ("geocode", {}, False),
    ],
)
def test_pipeline_uses_customer_ai_by_step(
    node_type: str, config: dict[str, Any] | None, needs_ai: bool
) -> None:
    assert pipeline_uses_customer_ai([(node_type, config)]) is needs_ai
    assert pipeline_uses_customer_ai([("function_run", {}), (node_type, config)]) is needs_ai


def test_a_mapping_step_needs_ai_exactly_when_the_runtime_applies_mappings() -> None:
    for config in ({"mode": "apply_mapping"}, {"mode": "reference"}, {"datatable_id": "x"}, {}):
        node = ExecutionNode(
            node_key="step",
            node_type="datatable_materialization",
            config=config,
            dependencies=[],
            enabled=True,
        )
        assert pipeline_uses_customer_ai([(node.node_type, config)]) is is_apply_mapping_node(node)


@pytest.mark.parametrize(("default_provider", "needs_ai"), [("exa", True), ("ddgs", False)])
def test_web_enrichment_without_a_provider_follows_the_deployment_default(
    monkeypatch: pytest.MonkeyPatch, default_provider: str, needs_ai: bool
) -> None:
    monkeypatch.setattr(settings, "web_search_default_provider", default_provider)
    assert pipeline_uses_customer_ai([("web_enrich", {"query_template": "{name}"})]) is needs_ai


def test_a_pipeline_with_no_ai_step_does_not_need_ai() -> None:
    assert pipeline_uses_customer_ai([]) is False
    assert (
        pipeline_uses_customer_ai(
            [("function_run", {}), ("datatable_materialization", {"mode": "reference"})]
        )
        is False
    )
