"""The destructive worker revalidates its reviewed preview after admission."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import backend.core.ontology.branch_scope as branch_scope
import backend.core.ops.drain_lease as drain_lease
import backend.core.runtime as core_runtime
import backend.modules.ontology.tabular_mapping.purge_preview as purge_preview
from backend.workers import runtime as worker_runtime
from backend.workers.tabular_mapping_purge import execute_mapping_purge

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("mapping_status", ["retired", "purged", "active"])
def test_destructive_worker_revalidates_exact_preview_before_writes(
    monkeypatch: pytest.MonkeyPatch,
    mapping_status: str,
) -> None:
    run_id = uuid.uuid4()
    preview_run_id = uuid.uuid4()
    project_id = uuid.uuid4()
    mapping_id = uuid.uuid4()
    run = SimpleNamespace(
        dry_run=False,
        scope="all",
        tenant_id=uuid.uuid4(),
        project_id=project_id,
        mapping_id=mapping_id,
        preview_run_id=preview_run_id,
    )
    mapping = SimpleNamespace(id=mapping_id, project_id=project_id, status=mapping_status)

    class FakeSession:
        def get(self, _model, requested_id):
            return run if requested_id == run_id else None

    @contextmanager
    def fake_bounded_session(*_args, **_kwargs):
        yield FakeSession()

    @contextmanager
    def fake_drain_lease(*_args, **_kwargs):
        yield

    checked: list[uuid.UUID] = []

    def reject_stale_preview(_session, *, mapping, preview_run_id, scope):
        checked.append(preview_run_id)
        raise ValueError("Mapping outputs changed after this preview")

    monkeypatch.setattr(core_runtime, "bounded_session", fake_bounded_session)
    monkeypatch.setattr(worker_runtime, "get_session", lambda: None)
    monkeypatch.setattr(
        branch_scope,
        "visible_scoped_row_or_none",
        lambda *_args, **_kwargs: mapping,
    )
    monkeypatch.setattr(drain_lease, "hold_drain_lease", fake_drain_lease)
    monkeypatch.setattr(
        purge_preview,
        "assert_reviewed_mapping_purge_preview_current",
        reject_stale_preview,
    )

    lease = SimpleNamespace(check=lambda: None, prepare_terminalization=lambda: None)
    with pytest.raises(
        ValueError, match="inactive" if mapping_status == "active" else "outputs changed"
    ):
        execute_mapping_purge(
            run_id=run_id,
            lease=lease,
            lease_token=uuid.uuid4(),
        )

    assert checked == ([] if mapping_status == "active" else [preview_run_id])
