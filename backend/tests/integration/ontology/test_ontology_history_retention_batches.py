"""The scheduled projection-run purge drains a backlog in committed batches."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import event
from sqlmodel import Session, select

import backend.core.ops.tasks.retention.ontology_history as history
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.tests.integration.ontology.test_ontology_history_retention import (
    NOW,
    OLD,
    _run,
    retention_windows,  # noqa: F401 - pytest fixture
)


def _remaining(session: Session) -> set[uuid.UUID]:
    session.expire_all()
    return {row.id for row in session.exec(select(OntologyProjectionRun)).all()}


def test_scheduled_purge_commits_each_batch_and_keeps_newest(
    db_session: Session,
    project: Project,
    retention_windows: None,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(history, "PROJECTION_RUN_PURGE_BATCH", 2)
    asset = uuid.uuid4()
    old_runs = [
        _run(
            project,
            started_at=OLD + timedelta(minutes=index),
            completed_at=OLD + timedelta(minutes=index),
            source_asset_id=asset,
        )
        for index in range(5)
    ]
    newest = _run(
        project,
        started_at=OLD + timedelta(hours=1),
        completed_at=OLD + timedelta(hours=1),
        source_asset_id=asset,
    )
    db_session.add_all([*old_runs, newest])
    db_session.commit()
    commits: list[bool] = []
    event.listen(db_session, "after_commit", lambda _session: commits.append(True))

    result = history.purge_expired_ontology_history(db_session, now=NOW)

    assert result.projection_runs_purged == 5
    assert len(commits) == 3
    assert _remaining(db_session) == {newest.id}


def test_admin_purge_stays_in_the_callers_transaction(
    db_session: Session,
    project: Project,
    retention_windows: None,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(history, "PROJECTION_RUN_PURGE_BATCH", 1)
    asset = uuid.uuid4()
    older = _run(project, started_at=OLD, completed_at=OLD, source_asset_id=asset)
    newest = _run(
        project,
        started_at=OLD + timedelta(minutes=1),
        completed_at=OLD + timedelta(minutes=1),
        source_asset_id=asset,
    )
    db_session.add_all([older, newest])
    db_session.commit()

    deleted = history.purge_projection_run_history(
        db_session,
        cutoff=NOW - timedelta(days=30),
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.rollback()

    assert deleted == 1
    assert _remaining(db_session) == {older.id, newest.id}


def test_equal_start_times_keep_the_highest_id(
    db_session: Session,
    project: Project,
    retention_windows: None,  # noqa: F811
) -> None:
    asset = uuid.uuid4()
    runs = [
        _run(project, started_at=OLD, completed_at=OLD, source_asset_id=asset) for _ in range(3)
    ]
    db_session.add_all(runs)
    db_session.commit()
    highest_id = max(run.id for run in runs)

    result = history.purge_expired_ontology_history(db_session, now=NOW)

    assert result.projection_runs_purged == 2
    assert _remaining(db_session) == {highest_id}
