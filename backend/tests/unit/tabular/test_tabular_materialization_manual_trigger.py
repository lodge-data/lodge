"""Manual materialization dispatch remains durable across broker failures."""

from __future__ import annotations

import uuid

import pytest

import backend.modules.ontology.projection.materialization_run_kind as run_kind
from backend.api.tabular_ontology import mappings

pytestmark = pytest.mark.unit


def test_postcommit_broker_failure_does_not_escape_manual_trigger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id = uuid.uuid4()
    calls: list[uuid.UUID] = []

    def unavailable_dispatch(*, run_id: uuid.UUID, project_branch_id: uuid.UUID | None) -> None:
        del project_branch_id
        calls.append(run_id)
        raise RuntimeError("broker unavailable")

    monkeypatch.setattr(run_kind, "dispatch_materialization_run", unavailable_dispatch)

    mappings._dispatch_materialization_runs({(run_id, None)})

    assert calls == [run_id]
