"""The scheduled refresh walks every project with active mappings and hands each
to the freshness module; one project's failure never stops the next."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from backend.core.ops.tasks.ontology import materialization_freshness as task


def test_each_project_is_refreshed_and_a_failure_does_not_stop_the_walk(monkeypatch) -> None:
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    projects = {a: SimpleNamespace(id=a), b: SimpleNamespace(id=b), c: SimpleNamespace(id=c)}
    refreshed: list[uuid.UUID] = []
    commits: list[str] = []

    class FakeSession:
        def get(self, _model, key):
            return projects.get(key)

        def commit(self):
            commits.append("commit")

        def rollback(self):
            commits.append("rollback")

    def refresh(session, *, project, actor_id, max_details, max_mappings):
        refreshed.append(project.id)
        if project.id == b:
            raise RuntimeError("enqueue exploded")
        assert actor_id is None and max_mappings == 12
        return {"queued_mappings": 2, "mappings": [{"mapping_name": "gdacs -> hazard"}]}

    monkeypatch.setattr(task, "projects_with_active_mappings", lambda _s: [a, b, c])
    monkeypatch.setattr(task, "refresh_stale_tabular_materializations", refresh)
    task.run_scheduled_materialization_freshness(FakeSession())  # type: ignore[arg-type]
    assert refreshed == [a, b, c]
    assert commits == ["commit", "rollback", "commit"]


def test_a_project_that_vanished_is_skipped(monkeypatch) -> None:
    gone = uuid.uuid4()

    class FakeSession:
        def get(self, _model, _key):
            return None

    monkeypatch.setattr(task, "projects_with_active_mappings", lambda _s: [gone])
    monkeypatch.setattr(
        task,
        "refresh_stale_tabular_materializations",
        lambda *a, **k: pytest.fail("must not refresh a missing project"),
    )
    task.run_scheduled_materialization_freshness(FakeSession())  # type: ignore[arg-type]
