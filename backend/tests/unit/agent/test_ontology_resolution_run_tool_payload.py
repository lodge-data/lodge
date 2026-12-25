from __future__ import annotations

import uuid

from backend.core.agent.ontology_workspace.query_tool import _resolution_run_payload
from backend.models.knowledge.identity_resolution import EntityResolutionRun


def test_resolution_run_tool_payload_is_compact_but_keeps_status_and_progress() -> None:
    run = EntityResolutionRun(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        contract_id=uuid.uuid4(),
        contract_version=3,
        entity_type_name="athlete",
        status="completed",
        engine="deterministic",
        counts={"entities": 612, "claims": 612},
        progress={"stage": "complete", "processed": 612},
        metadata_json={"large_diagnostic": "x" * 100_000},
    )

    payload = _resolution_run_payload(run)

    assert payload["status"] == "completed"
    assert payload["counts"] == {"entities": 612, "claims": 612}
    assert payload["progress"] == {"stage": "complete", "processed": 612}
    assert "metadata_json" not in payload
