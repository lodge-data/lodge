"""The purge worker reports progress from the reserved progress pool."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import backend.core.ontology.branch_scope as branch_scope
import backend.core.ontology.purge.mapping as purge_mapping
import backend.core.ops.drain_lease as drain_lease
import backend.core.runtime as core_runtime
import backend.core.runtime.sessions as runtime_sessions
import backend.modules.ontology.tabular_mapping.purge_runs as purge_runs
from backend.workers import runtime as worker_runtime
from backend.workers.tabular_mapping_purge import execute_mapping_purge

pytestmark = pytest.mark.unit


def test_preview_progress_uses_the_progress_pool_not_the_work_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A purge holds the worker pool's connection for its whole transaction.

    The materialization lane runs that pool at size one with no overflow, so
    publishing a stage through the same pool waited thirty seconds and failed
    with "QueuePool limit of size 1 overflow 0 reached" on every preview.
    """

    run_id = uuid.uuid4()
    project_id = uuid.uuid4()
    mapping_id = uuid.uuid4()
    run = SimpleNamespace(
        dry_run=True,
        scope="all",
        requested_by=None,
        tenant_id=uuid.uuid4(),
        project_id=project_id,
        mapping_id=mapping_id,
        preview_run_id=None,
    )
    mapping = SimpleNamespace(id=mapping_id, project_id=project_id, status="active")

    class FakeSession:
        def get(self, _model, requested_id):
            return run if requested_id == run_id else None

        def commit(self) -> None:
            return None

    @contextmanager
    def fake_bounded_session(*_args, **_kwargs):
        yield FakeSession()

    @contextmanager
    def fake_drain_lease(*_args, **_kwargs):
        yield

    def work_pool_session():
        raise AssertionError("progress must not check out the worker pool")

    factories: list[object] = []

    def capture_progress(**kwargs):
        factories.append(kwargs["session_factory"])

    def fake_purge(_session, *, mapping, tenant_id, actor_id, dry_run, progress_callback):
        progress_callback("entities", {"entities": 3})
        return SimpleNamespace(to_payload=lambda: {"entities": 3})

    monkeypatch.setattr(core_runtime, "bounded_session", fake_bounded_session)
    monkeypatch.setattr(worker_runtime, "get_session", work_pool_session)
    monkeypatch.setattr(branch_scope, "visible_scoped_row_or_none", lambda *_a, **_k: mapping)
    monkeypatch.setattr(drain_lease, "hold_drain_lease", fake_drain_lease)
    monkeypatch.setattr(purge_mapping, "purge_tabular_mapping_outputs", fake_purge)
    monkeypatch.setattr(purge_runs, "assert_mapping_purge_not_cancelled", lambda *_a, **_k: None)
    monkeypatch.setattr(purge_runs, "record_mapping_purge_progress", capture_progress)
    monkeypatch.setattr(purge_runs, "complete_mapping_purge_run", lambda *_a, **_k: None)

    lease = SimpleNamespace(check=lambda: None, prepare_terminalization=lambda: None)
    execute_mapping_purge(run_id=run_id, lease=lease, lease_token=uuid.uuid4())

    assert factories == [runtime_sessions.progress_session]
