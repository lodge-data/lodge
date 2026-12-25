"""A run its reader may not verify still says where it failed, and why it is hidden."""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.api.managed_pipelines import helpers
from backend.api.managed_pipelines.run_redaction import (
    ACCESS_REFRESHING,
    INPUTS_NOT_READABLE,
    _run_read_refused,
)
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineSnapshotRefused,
    ManagedPipelineValidationError,
)

_NOW = datetime(2026, 11, 12, tzinfo=timezone.utc)
_TABLE = str(uuid.uuid4())


def _node(run_id, **values):
    fields = {
        "id": uuid.uuid4(),
        "run_id": run_id,
        "definition_id": uuid.uuid4(),
        "node_id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "node_key": "map_records",
        "node_type": "apply_mapping",
        "status": "failed",
        "attempt_count": 1,
        "input_fingerprints": {"input": "secret-fingerprint"},
        "output_assets": [{"asset_kind": "datatable", "asset_id": _TABLE}],
        "counts": {"rows": 539},
        "error_samples": [{"message": "Athlete Secret has no record", "kind": "RuntimeError"}],
        "skipped_reason": None,
        "started_at": _NOW,
        "completed_at": _NOW,
        "created_at": _NOW,
        "updated_at": _NOW,
    }
    return SimpleNamespace(**{**fields, **values})


def _run(**values):
    fields = {
        "id": uuid.uuid4(),
        "tenant_id": uuid.uuid4(),
        "definition_id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "trigger_id": None,
        "project_branch_id": None,
        "run_key": "run",
        "definition_version": 1,
        "trigger_reason": "schedule",
        "status": "failed",
        "actor_id": uuid.uuid4(),
        "service_identity": "secret-identity",
        "input_fingerprints": {"input": "secret-fingerprint"},
        "output_assets": [{"asset_kind": "datatable", "asset_id": _TABLE}],
        "aggregate_counts": {"rows": 539},
        "terminal_error_summary": "Step map_records failed: Athlete Secret has no record",
        "started_at": _NOW,
        "completed_at": _NOW,
        "created_at": _NOW,
        "updated_at": _NOW,
    }
    return SimpleNamespace(**{**fields, **values})


@pytest.mark.parametrize(
    ("reason", "because"),
    [
        (ACCESS_REFRESHING, "access to the pipeline's tables is being recalculated"),
        (INPUTS_NOT_READABLE, "the run saved content you cannot read"),
    ],
)
def test_a_refused_run_names_the_failed_step_and_why_it_is_withheld(reason, because):
    run = _run()
    read = _run_read_refused(run, [_node(run.id)], reason)

    assert read.content_withheld is True
    assert read.content_withheld_reason == reason
    assert read.terminal_error_summary.startswith("Step map_records failed. ")
    assert read.terminal_error_summary.endswith(
        f"Its error details are withheld because {because}."
    )
    dumped = read.model_dump_json()
    assert "Secret" not in dumped and "secret" not in dumped
    (node,) = read.nodes
    assert node.content_withheld_reason == reason
    assert node.error_samples == [] and node.counts == {} and node.output_assets == []


def test_a_refused_run_without_a_step_error_keeps_a_general_explanation():
    run = _run()
    read = _run_read_refused(run, [_node(run.id, error_samples=[])], ACCESS_REFRESHING)
    assert read.terminal_error_summary == (
        "Run error details are withheld because access to the pipeline's tables is being "
        "recalculated."
    )


def test_a_refused_run_that_did_not_fail_reports_no_error():
    run = _run(status="succeeded", terminal_error_summary=None)
    read = _run_read_refused(run, [_node(run.id, status="succeeded")], INPUTS_NOT_READABLE)
    assert read.terminal_error_summary is None


@pytest.mark.parametrize(
    ("refreshing", "reason"), [(True, ACCESS_REFRESHING), (False, INPUTS_NOT_READABLE)]
)
def test_the_refusal_reason_follows_the_run_tables_access_refresh(monkeypatch, refreshing, reason):
    asked = []

    def table_held(_session, tables):
        asked.append(list(tables))
        return refreshing

    monkeypatch.setattr(
        "backend.modules.permissions.data_access.record_holds.table_held",
        table_held,
    )
    run = _run()
    other = str(uuid.uuid4())
    nodes = [
        _node(run.id),
        _node(
            run.id,
            output_assets=[
                {"asset_kind": "datatable", "asset_id": other},
                {"asset_kind": "datatable", "asset_id": _TABLE},
                {"asset_kind": "sync_job", "asset_id": str(uuid.uuid4())},
            ],
        ),
    ]
    refused = ManagedPipelineSnapshotRefused("refused")
    assert helpers._refusal_reason(object(), run, nodes, [], refused) == reason
    assert asked == [sorted({_TABLE, other})]


def test_a_run_that_fails_verification_is_never_reported_as_refreshing(monkeypatch):
    monkeypatch.setattr(
        "backend.modules.permissions.data_access.record_holds.table_held",
        lambda *_a: pytest.fail("only an access refusal can be explained by a refresh"),
    )
    run = _run()
    nodes = [_node(run.id, output_assets=[{"asset_kind": "datatable", "asset_id": _TABLE}])]
    mismatch = ManagedPipelineValidationError("Saved pipeline aggregate does not match")
    assert helpers._refusal_reason(object(), run, nodes, [], mismatch) == INPUTS_NOT_READABLE


def test_a_run_with_no_saved_tables_is_never_reported_as_refreshing(monkeypatch):
    monkeypatch.setattr(
        "backend.modules.permissions.data_access.record_holds.table_held",
        lambda *_a: pytest.fail("no table to check"),
    )
    run = _run()
    refused = ManagedPipelineSnapshotRefused("refused")
    assert helpers._refusal_reason(
        object(), run, [_node(run.id, output_assets=[])], [], refused
    ) == (INPUTS_NOT_READABLE)


def test_blocked_connection_step_keeps_its_fix_when_details_are_withheld() -> None:
    run = _run(status="blocked", terminal_error_summary="Step sync_connector blocked.")
    stopped = (
        "Asana is stopped by the error from its last sync. Ask its owner, Info, to open "
        "the connection and save it, or sign in again, to start it again."
    )
    node = _node(
        run.id,
        node_key="sync_connector",
        node_type="connector_sync",
        status="blocked",
        error_samples=[{"message": stopped, "kind": "connection_required"}],
    )

    read = _run_read_refused(run, [node], INPUTS_NOT_READABLE)

    assert read.terminal_error_summary == f"Step sync_connector blocked. {stopped}"
    assert read.nodes[0].error_samples == []
