"""The Postgres snapshot of a cohort summary projection, against the real table.

It is the durable half of the serving contract: one row per shape, replaced on
publish, isolated by branch, and collected with the registry.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import update
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.summary_projection_snapshots import SummaryProjectionSnapshot
from backend.modules.ontology.timeseries import summary_snapshot_store as store

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _snapshot_access_scope(project: Project, admin_user: User):
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        yield


def _publish(
    session: Session, project: Project, shape_id: str, revision: str, index=b"i", body=b"b"
):
    store.publish(
        session,
        shape_id=shape_id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        revision=revision,
        cache_prefix=f"prefix:{revision}",
        index_payload=index,
        summaries_payload=body,
    )


def test_a_publish_replaces_the_shape_row_so_no_superseded_revision_remains(
    db_session: Session, project: Project
) -> None:
    _publish(db_session, project, "shape-a", "r1", body=b"old" * 100)
    _publish(db_session, project, "shape-a", "r2", body=b"new")

    assert store.count(db_session) == 1
    snapshot = store.load(db_session, "shape-a", "summaries")
    assert (snapshot.revision, snapshot.cache_prefix, snapshot.payload) == (
        "r2",
        "prefix:r2",
        b"new",
    )
    assert store.load(db_session, "shape-a", "index").payload == b"i"
    assert store.revision_of(db_session, "shape-a") == "r2"


def test_a_payload_that_was_too_large_to_store_is_a_miss_not_an_error(
    db_session: Session, project: Project
) -> None:
    _publish(db_session, project, "shape-b", "r1", index=b"i", body=None)

    assert store.load(db_session, "shape-b", "summaries") is None
    assert store.load(db_session, "shape-b", "index").payload == b"i"
    assert store.revision_of(db_session, "shape-b") is None
    assert store.load(db_session, "unknown", "index") is None


def test_delete_shape_removes_only_that_shape(db_session: Session, project: Project) -> None:
    _publish(db_session, project, "shape-c", "r1")
    _publish(db_session, project, "shape-d", "r1")

    store.delete_shape(db_session, "shape-c")

    assert store.load(db_session, "shape-c", "index") is None
    assert store.load(db_session, "shape-d", "index") is not None


def test_a_branch_reads_and_writes_only_its_own_copy_of_a_shape(
    db_session: Session, project: Project, admin_user: User
) -> None:
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="b", created_by=admin_user.id
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    _publish(db_session, project, "main-shape", "r1")

    with selected_branch_scope(branch.id):
        assert store.load(db_session, "main-shape", "index") is None
        _publish(db_session, project, "branch-shape", "r1", body=b"branch")
        assert store.load(db_session, "branch-shape", "summaries").payload == b"branch"
        row = db_session.query(SummaryProjectionSnapshot).filter_by(shape_id="branch-shape").one()
        assert row.project_branch_id == branch.id

    assert store.load(db_session, "branch-shape", "summaries") is None
    assert store.load(db_session, "main-shape", "index") is not None


def test_orphans_are_collected_across_branches_from_an_unscoped_sweep(
    db_session: Session, project: Project, admin_user: User
) -> None:
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="o", created_by=admin_user.id
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    _publish(db_session, project, "main-old", "r1")
    _publish(db_session, project, "main-kept", "r1")
    _publish(db_session, project, "main-fresh", "r1")
    with selected_branch_scope(branch.id):
        _publish(db_session, project, "branch-old", "r1")
    long_ago = datetime.now(timezone.utc) - timedelta(days=45)
    for scope, shapes in ((None, ["main-old", "main-kept"]), (branch.id, ["branch-old"])):
        with selected_branch_scope(scope):
            db_session.execute(
                update(SummaryProjectionSnapshot)
                .where(SummaryProjectionSnapshot.shape_id.in_(shapes))
                .values(updated_at=long_ago)
            )
            db_session.commit()

    deleted = store.delete_orphans(db_session, {"main-kept"}, idle_days=30)

    assert deleted == 2
    assert store.load(db_session, "main-old", "index") is None
    assert store.load(db_session, "main-kept", "index") is not None
    assert store.load(db_session, "main-fresh", "index") is not None
    with selected_branch_scope(branch.id):
        assert store.load(db_session, "branch-old", "index") is None


def test_the_payload_round_trips_a_realistic_compressed_cohort(
    db_session: Session, project: Project
) -> None:
    import os

    payload = os.urandom(4 * 1024 * 1024)  # incompressible, like a compressed packed cohort
    _publish(db_session, project, "shape-big", "r1", index=b"i", body=payload)

    started = time.perf_counter()
    loaded = store.load(db_session, "shape-big", "summaries")
    elapsed = time.perf_counter() - started

    assert loaded.payload == payload
    assert elapsed < 2.0, elapsed


def test_project_deletion_cascades_to_its_snapshots(db_session: Session, project: Project) -> None:
    _publish(db_session, project, "shape-e", "r1")
    project_id = project.id

    db_session.delete(project)
    db_session.commit()

    assert db_session.query(SummaryProjectionSnapshot).filter_by(project_id=project_id).count() == 0


def test_a_merged_branch_snapshot_is_collected_although_the_branch_is_read_only(
    db_session: Session, project: Project, admin_user: User
) -> None:
    # The guard refuses data writes into a branch that joined Main; collecting
    # that branch's cached snapshot must not hit it.
    from sqlalchemy import delete

    from backend.core.ontology.branch_scope import BranchScopeViolation

    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="merged", created_by=admin_user.id
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    with selected_branch_scope(branch.id):
        _publish(db_session, project, "merged-one", "r1")
        _publish(db_session, project, "merged-old", "r1")
        db_session.execute(
            update(SummaryProjectionSnapshot)
            .where(SummaryProjectionSnapshot.shape_id == "merged-old")
            .values(updated_at=datetime.now(timezone.utc) - timedelta(days=45))
        )
        db_session.commit()
    branch.status = "merged"
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id), pytest.raises(BranchScopeViolation):
        db_session.execute(
            delete(SummaryProjectionSnapshot).where(
                SummaryProjectionSnapshot.shape_id == "merged-one"
            )
        )
    db_session.rollback()

    store.delete_shape(db_session, "merged-one")
    collected = store.delete_orphans(db_session, set(), idle_days=30)

    assert collected == 1
    remaining = {
        row.shape_id
        for row in db_session.query(SummaryProjectionSnapshot)
        .execution_options(include_all_project_branches=True)
        .all()
    }
    assert {"merged-one", "merged-old"}.isdisjoint(remaining)
