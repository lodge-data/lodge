"""Branch execution advertises deployment protection through terminalization."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import backend.core.ops.drain_lease as drain
import backend.core.runtime as lifecycle
import backend.core.runtime.interruption as interruption
import backend.modules.project_branches.merge as merge
import backend.modules.project_branches.run_kind as run_kind
import backend.workers.runtime as runtime
from backend.workers.project_branches import run_project_branch_actor

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("outcome", ["success", "cancel", "error", "lease_lost"])
@pytest.mark.parametrize(
    "action", ["stage", "unstage", "commit", "revert", "rebase", "merge", "delete"]
)
def test_actor_holds_drain_through_work_and_terminalization(monkeypatch, outcome, action):
    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        branch_id=uuid.uuid4(),
        lease_token=uuid.uuid4(),
        cancel_requested=False,
        action=action,
    )
    keys = {}
    client = Mock()
    client.set.side_effect = lambda key, value, **kwargs: keys.update({key: value})
    client.delete.side_effect = lambda key: keys.pop(key)
    monkeypatch.setattr(drain, "_redis_client", lambda: client)
    session = Mock()
    session.get.return_value = run
    session.execute.return_value = SimpleNamespace(rowcount=0)

    @contextmanager
    def sessions():
        yield session

    def protected():
        assert len(keys) == 1
        key, label = next(iter(keys.items()))
        assert key.startswith("job:active:project-branch:")
        assert label.startswith(f"run={run.id} host=")
        assert label.endswith(" resume=handoff") == (action in {"stage", "unstage"})

    lease = Mock()
    lease.prepare_terminalization.side_effect = protected

    @contextmanager
    def lease_scope(*args, **kwargs):
        protected()
        try:
            yield lease
        finally:
            protected()

    monkeypatch.setattr(runtime, "get_session", sessions)
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(lifecycle, "run_lease", lease_scope)
    monkeypatch.setattr(run_kind, "apply_branch_run_timeouts", lambda session: None)
    monkeypatch.setattr(merge, "claim_branch_run", lambda *args, **kwargs: run)
    terminals = []
    published = []
    monkeypatch.setattr(
        lifecycle, "report_progress", lambda *args, **kwargs: published.append(kwargs)
    )

    def work(*args, **kwargs):
        protected()
        kwargs["publish_progress"]("copying_commit", 1, 2, 5)
        if outcome == "cancel":
            raise merge.BranchRunCancelled("cancelled")
        if outcome == "error":
            raise ValueError("failed")
        if outcome == "lease_lost":
            raise lifecycle.RunLeaseLost("lost")
        return {}

    def complete(*args, **kwargs):
        protected()
        terminals.append("complete")
        timings = kwargs["progress"]["stage_timings"]
        assert kwargs["progress"]["total"] == 2
        assert set(timings["publishes"]) >= {"copying_commit", "after_last_progress"}
        assert timings["records"] == {"copying_commit": 5.0}

    def fail(*args, **kwargs):
        protected()
        terminals.append("failed")

    monkeypatch.setattr(merge, "execute_branch_run", work)
    monkeypatch.setattr(merge, "complete_branch_run", complete)
    monkeypatch.setattr(merge, "fail_branch_run", fail)
    if outcome == "lease_lost":
        with pytest.raises(lifecycle.RunLeaseLost):
            run_project_branch_actor.fn(str(run.id))
        assert terminals == []
    elif outcome == "error":
        with pytest.raises(ValueError, match="failed"):
            run_project_branch_actor.fn(str(run.id))
        assert terminals == ["failed"]
    else:
        run_project_branch_actor.fn(str(run.id))
        assert terminals == ["complete" if outcome == "success" else "failed"]
    assert not keys
    client.delete.assert_called_once()
    # Every batch carries the timings; a run that never completes flushes
    # its unwind as the tail before terminalization.
    assert "copying_commit" in published[0]["values"]["progress"]["stage_timings"]["seconds"]
    tail = [p for p in published if "stage" not in p]
    assert len(tail) == (0 if outcome == "success" else 1)


def test_unclaimed_actor_does_not_hold_deployment(monkeypatch):
    run = SimpleNamespace(tenant_id=uuid.uuid4(), branch_id=uuid.uuid4())
    session = Mock()
    session.get.return_value = run
    session.execute.return_value = SimpleNamespace(rowcount=0)

    @contextmanager
    def sessions():
        yield session

    client_factory = Mock()
    monkeypatch.setattr(drain, "_redis_client", client_factory)
    monkeypatch.setattr(runtime, "get_session", sessions)
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(merge, "claim_branch_run", lambda *args, **kwargs: None)
    run_project_branch_actor.fn(str(uuid.uuid4()))
    client_factory.assert_not_called()


def test_shutdown_hands_run_back_instead_of_failing_it(monkeypatch):
    """A deploy restart through a resumable lease must not burn the merge."""
    from dramatiq.middleware import Shutdown

    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        branch_id=uuid.uuid4(),
        lease_token=uuid.uuid4(),
        cancel_requested=False,
        action="revert",
    )
    client = Mock()
    monkeypatch.setattr(drain, "_redis_client", lambda: client)
    session = Mock()
    session.get.return_value = run
    session.execute.return_value = SimpleNamespace(rowcount=0)

    @contextmanager
    def sessions():
        yield session

    @contextmanager
    def lease_scope(*args, **kwargs):
        yield Mock()

    def interrupted(*args, **kwargs):
        raise Shutdown()

    handoffs = []
    monkeypatch.setattr(runtime, "get_session", sessions)
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(lifecycle, "run_lease", lease_scope)
    monkeypatch.setattr(
        interruption,
        "handoff_interrupted_run",
        lambda _session, kind, run_id, *, lease_token: handoffs.append(
            (kind.name, run_id, lease_token)
        ),
    )
    monkeypatch.setattr(run_kind, "apply_branch_run_timeouts", lambda session: None)
    monkeypatch.setattr(merge, "claim_branch_run", lambda *args, **kwargs: run)
    monkeypatch.setattr(merge, "execute_branch_run", interrupted)
    failed = Mock()
    monkeypatch.setattr(merge, "fail_branch_run", failed)

    assert run_project_branch_actor.options["notify_shutdown"] is True
    with pytest.raises(Shutdown):
        run_project_branch_actor.fn(str(run.id))
    assert handoffs == [(run_kind.BRANCH_RUN_KIND.name, run.id, run.lease_token)]
    failed.assert_not_called()
    client.delete.assert_called_once()
