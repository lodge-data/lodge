from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.core.agent.workflow_automation.generation import (
    _validate_stream_workflow_fit,
)

pytestmark = pytest.mark.unit


def test_manual_email_delivery_graph_does_not_require_streaming() -> None:
    _validate_stream_workflow_fit(
        _NoDbSession(),
        project=_project_stub(),
        payload={
            "triggers": [{"trigger_key": "manual", "trigger_type": "manual"}],
            "agent_nodes": [{"node_key": "draft_email", "node_type": "agent_run"}],
            "ontology_nodes": [
                {
                    "node_key": "mark_delivery_succeeded",
                    "node_type": "operation_execute",
                }
            ],
        },
    )


def test_delivery_words_never_change_structured_validation() -> None:
    payload = {
        "triggers": [{"trigger_key": "manual", "trigger_type": "manual"}],
        "agent_nodes": [
            {
                "node_key": "delivery",
                "node_type": "agent_run",
                "goal_prompt": "Record successful live delivery and deliveries.",
            }
        ],
    }
    _validate_stream_workflow_fit(
        _NoDbSession(),
        project=_project_stub(),
        payload=payload,
    )


def test_stream_analytics_requires_explicit_stream_trigger() -> None:
    with pytest.raises(ValueError, match="trigger_type='stream'"):
        _validate_stream_workflow_fit(
            _NoDbSession(),
            project=_project_stub(),
            payload={
                "triggers": [{"trigger_key": "manual", "trigger_type": "manual"}],
                "analytics_nodes": [
                    {"node_key": "prices", "node_type": "stream_analytics"}
                ],
            },
        )


def test_stream_trigger_rejects_polling_connector() -> None:
    connector_id = str(uuid.uuid4())
    with pytest.raises(ValueError, match="supports streaming"):
        _validate_stream_workflow_fit(
            _NoDbSession(),
            project=_project_stub(),
            payload={
                "triggers": [
                    {
                        "trigger_key": "prices",
                        "trigger_type": "stream",
                        "config": {"connector_id": connector_id},
                    }
                ],
                "connector_nodes": [
                    {
                        "node_key": "prices",
                        "node_type": "connector_sync",
                        "config": {
                            "connector_id": connector_id,
                            "connector_type": "coingecko",
                        },
                    }
                ],
            },
        )


def test_stream_trigger_accepts_stream_capable_connector() -> None:
    connector_id = str(uuid.uuid4())
    _validate_stream_workflow_fit(
        _NoDbSession(),
        project=_project_stub(),
        payload={
            "triggers": [
                {
                    "trigger_key": "prices",
                    "trigger_type": "stream",
                    "config": {"connector_id": connector_id},
                }
            ],
            "connector_nodes": [
                {
                    "node_key": "prices",
                    "node_type": "connector_sync",
                    "config": {
                        "connector_id": connector_id,
                        "connector_type": "coinbase_market_data",
                    },
                }
            ],
            "analytics_nodes": [
                {"node_key": "analytics", "node_type": "stream_analytics"}
            ],
        },
    )


def _project_stub():
    return SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())


class _NoDbSession:
    def get(self, *args, **kwargs):  # pragma: no cover - guards accidental DB access
        raise AssertionError("structured validator should not need database access")
