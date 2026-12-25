from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.modules.ontology.identity_resolution.runs.fixpoint_frontier import (
    resolution_run_frontier_entity_ids,
)


def test_resolution_run_frontier_recovers_both_decision_endpoints() -> None:
    left_id = uuid.uuid4()
    shared_id = uuid.uuid4()
    right_id = uuid.uuid4()
    captured: dict[str, object] = {}

    class FakeSession:
        def execute(self, statement, params):
            captured["sql"] = str(statement)
            captured["params"] = params
            return [
                SimpleNamespace(
                    source_entity_id=left_id,
                    candidate_entity_id=shared_id,
                ),
                SimpleNamespace(
                    source_entity_id=shared_id,
                    candidate_entity_id=right_id,
                ),
            ]

    run_id = uuid.uuid4()
    frontier = resolution_run_frontier_entity_ids(FakeSession(), run_id=run_id)  # type: ignore[arg-type]

    assert frontier == {left_id, shared_id, right_id}
    assert captured["params"] == {"run_id": run_id}
    assert "resolution_run_id = :run_id" in str(captured["sql"])
