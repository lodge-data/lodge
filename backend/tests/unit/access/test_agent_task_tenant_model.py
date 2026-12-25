"""Agent tasks use the model their project's tenant configured."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.managed_pipelines import agent_task_runtime

pytestmark = pytest.mark.unit


def test_the_agent_is_resolved_in_the_projects_tenant_scope(monkeypatch) -> None:
    """A worker has no ambient tenant; without the scope the tenant's
    agent_model was ignored and every agent task ran on the deployment default."""
    tenant_id = uuid.uuid4()
    seen: list[object] = []

    def _get_active_agent(session):
        seen.append(get_tenant_id())
        return SimpleNamespace(model="tenant-model")

    monkeypatch.setattr(agent_task_runtime, "get_active_agent", _get_active_agent)

    agent = agent_task_runtime.active_agent_for_project(
        object(), SimpleNamespace(tenant_id=tenant_id)
    )

    assert agent.model == "tenant-model"
    assert seen == [tenant_id]
    assert get_tenant_id() is None
