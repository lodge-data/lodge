"""Compaction beside a concurrent Main writer, on committed rows and two connections.

A Main writer holding a member row is skipped (``FOR UPDATE SKIP LOCKED``), not
waited on; the revisit pass relabels the row once the writer commits, and the
writer's change survives. A table lock that outlasts every retry ends the run's
slice (``incomplete``) without touching Main.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.models.project_main_members import ProjectMainMember, ProjectMainMemberLayer
from backend.models.projects.projects import Project
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.support.acting_person import acting_as
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.main_compaction import compact

pytestmark = pytest.mark.integration

ROWS = 40


@pytest.fixture
def member(engine: Engine) -> Iterator[dict[str, Any]]:
    """A committed layered member with ``ROWS`` entities, removed afterwards."""

    ids: dict[str, Any] = {}
    with Session(engine) as session:
        user = User(
            tenant_id=DEFAULT_TEST_TENANT_ID,
            email=f"compaction-{uuid.uuid4().hex[:8]}@test.local",
            display_name="compaction",
        )
        session.add(user)
        session.flush()
        project = Project(tenant_id=DEFAULT_TEST_TENANT_ID, name="compaction", owner_id=user.id)
        session.add(project)
        session.flush()
        branch = ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="member",
            clock_at=datetime.now(timezone.utc),
            status="active",
        )
        session.add(branch)
        session.commit()
        ids.update(user=user.id, project=project.id, branch=branch.id)
        with acting_as(user.id, project.tenant_id), selected_branch_scope(branch.id):
            entities = [
                Entity(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    project_branch_id=branch.id,
                    entity_type="player",
                    canonical_name=f"player {index}",
                )
                for index in range(ROWS)
            ]
            session.add_all(entities)
            session.flush()
            ids["entities"] = [entity.id for entity in entities]
            session.commit()
        branch.status = "merged"
        commit = ProjectBranchCommit(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch.id,
            message="merge",
            tree_fingerprint="f",
            seq=1,
        )
        run = ProjectBranchMergeRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch.id,
            action="merge",
        )
        session.add_all([branch, commit, run])
        session.flush()
        session.add(
            ProjectMainMember(
                tenant_id=project.tenant_id,
                project_id=project.id,
                branch_id=branch.id,
                merge_run_id=run.id,
                commit_id=commit.id,
                joined_at=datetime.now(timezone.utc),
            )
        )
        session.flush()
        session.add(ProjectMainMemberLayer(tenant_id=project.tenant_id, branch_id=branch.id))
        session.commit()
    try:
        # The Main writer and the row counts below are the owner's.
        with acting_as(ids["user"], DEFAULT_TEST_TENANT_ID):
            yield ids
    finally:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM projects WHERE id = :p"), {"p": ids["project"]})
            connection.execute(text("DELETE FROM users WHERE id = :u"), {"u": ids["user"]})


def _labelled(engine: Engine, branch_id: uuid.UUID) -> int:
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT count(*) FROM entities WHERE project_branch_id = :b"), {"b": branch_id}
        ).scalar_one()


def test_a_row_held_by_a_main_writer_is_skipped_then_revisited(
    engine: Engine, member: dict[str, Any]
) -> None:
    victim = member["entities"][ROWS // 2]
    writer = engine.connect()
    transaction = writer.begin()
    try:
        # A Main writer edits a member row (it stays Main, with its label).
        writer.execute(
            text("UPDATE entities SET properties = '{\"edited\": true}' WHERE id = :id"),
            {"id": victim},
        )
        with Session(engine) as session, branch_worker_scope(session):
            outcome, progress = compact(session, member["branch"])
        # Everything but the held row moved; the member is not flipped.
        assert outcome == "incomplete"
        assert progress.relabelled == ROWS - 1
        assert _labelled(engine, member["branch"]) == 1
        transaction.commit()
    finally:
        writer.close()

    with Session(engine) as session, branch_worker_scope(session):
        outcome, _progress = compact(session, member["branch"])
    assert outcome == "compacted"
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT project_branch_id, properties FROM entities WHERE id = :id"),
            {"id": victim},
        ).one()
        state = connection.execute(
            text("SELECT state FROM project_main_members WHERE branch_id = :b"),
            {"b": member["branch"]},
        ).scalar_one()
    assert row.project_branch_id is None
    assert row.properties == {"edited": True}
    assert state == "compacted"


def test_a_table_lock_outlasting_the_retries_ends_the_slice(
    engine: Engine, member: dict[str, Any]
) -> None:
    writer = engine.connect()
    transaction = writer.begin()
    try:
        writer.execute(text("LOCK TABLE entities IN SHARE MODE"))
        with Session(engine) as session, branch_worker_scope(session):
            outcome, progress = compact(session, member["branch"])
        # The slice ends without touching Main; the next run resumes.
        assert outcome == "incomplete" and progress.relabelled == 0
        assert _labelled(engine, member["branch"]) == ROWS
    finally:
        transaction.rollback()
        writer.close()
    with Session(engine) as session, branch_worker_scope(session):
        outcome, progress = compact(session, member["branch"])
    assert outcome == "compacted"
    assert progress.relabelled == ROWS
