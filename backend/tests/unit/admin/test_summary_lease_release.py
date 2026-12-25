"""Summary worker releases its lease on errors and shutdown."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from dramatiq.middleware import Shutdown


def test_worker_always_releases_queue_lease_when_refresh_fails(monkeypatch) -> None:
    from backend.workers import ontology_summary as worker

    released: list[dict[str, str]] = []

    @contextmanager
    def fake_scope(_branch_id):
        yield

    @contextmanager
    def fake_session():
        yield SimpleNamespace()

    monkeypatch.setattr(
        "backend.core.ontology.branch_scope.selected_branch_scope",
        fake_scope,
    )
    monkeypatch.setattr(
        "backend.core.project_branches.runtime.resolve_project_branch_argument",
        lambda branch_id: branch_id,
    )
    monkeypatch.setattr(worker, "_release_idle_delivery", lambda *_args: False)
    monkeypatch.setattr(
        worker, "acquire_refresh_slot", lambda _client: SimpleNamespace(release=lambda: None)
    )
    monkeypatch.setattr(worker._runtime, "get_session", fake_session)
    monkeypatch.setattr(
        worker,
        "refresh_summary_shape",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("refresh failed")),
    )
    monkeypatch.setattr(
        worker,
        "SummaryWorkerLease",
        lambda *_args, **_kwargs: SimpleNamespace(
            acquire=lambda: True, owned=lambda: True, release=lambda: released.append(descriptor)
        ),
    )
    descriptor = {"_shape_id": "shape-1"}
    monkeypatch.setattr(worker, "_client", lambda: None)

    try:
        worker.refresh_summary_projection.fn(descriptor, None)
    except RuntimeError as exc:
        assert str(exc) == "refresh failed"
    else:  # pragma: no cover - protects the assertion above
        raise AssertionError("worker must surface refresh failure")

    assert released == [descriptor]


def test_summary_projection_shutdown_releases_lease_for_scheduled_retry(monkeypatch) -> None:
    from backend.workers import ontology_summary as worker

    released: list[dict[str, str]] = []

    @contextmanager
    def fake_scope(_branch_id):
        yield

    @contextmanager
    def fake_session():
        yield SimpleNamespace()

    monkeypatch.setattr(
        "backend.core.ontology.branch_scope.selected_branch_scope",
        fake_scope,
    )
    monkeypatch.setattr(
        "backend.core.project_branches.runtime.resolve_project_branch_argument",
        lambda branch_id: branch_id,
    )
    monkeypatch.setattr(worker, "_release_idle_delivery", lambda *_args: False)
    monkeypatch.setattr(
        worker, "acquire_refresh_slot", lambda _client: SimpleNamespace(release=lambda: None)
    )
    monkeypatch.setattr(worker._runtime, "get_session", fake_session)
    monkeypatch.setattr(
        worker,
        "refresh_summary_shape",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(Shutdown("worker is draining")),
    )
    monkeypatch.setattr(
        worker,
        "SummaryWorkerLease",
        lambda *_args, **_kwargs: SimpleNamespace(
            acquire=lambda: True, owned=lambda: True, release=lambda: released.append(descriptor)
        ),
    )
    descriptor = {"_shape_id": "shape-1"}
    monkeypatch.setattr(worker, "_client", lambda: None)

    with pytest.raises(Shutdown):
        worker.refresh_summary_projection.fn(descriptor, None)

    assert released == [descriptor]
