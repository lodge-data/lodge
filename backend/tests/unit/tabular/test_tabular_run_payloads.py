"""The mapping run response preserves every recorded failure."""

from types import SimpleNamespace

from backend.core.agent.ontology_workspace import tabular_run_payloads


def test_run_payload_includes_all_failures(monkeypatch):
    failures = [{"row": index} for index in range(15)]
    run = SimpleNamespace(
        id="run",
        mapping_id="mapping",
        status="failed",
        stage="materializing",
        rows_processed=15,
        rows_total=15,
        row_count=15,
        entity_count=0,
        relationship_count=0,
        failed_row_count=15,
        failures=failures,
        execution_options=None,
        started_at=None,
        completed_at=None,
        lease_expires_at=None,
        cancel_requested_at=None,
        error=None,
    )
    monkeypatch.setattr(tabular_run_payloads, "run_is_stalled", lambda _run: False)

    assert tabular_run_payloads._run_payload(run)["failures"] == failures
