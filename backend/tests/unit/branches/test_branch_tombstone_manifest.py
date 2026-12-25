"""Lossless, bounded-memory skip decisions for graph tombstones in real Postgres."""

import tracemalloc
import uuid
from time import perf_counter
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch, ProjectBranchCommit
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    record_branch_change,
    set_change_staged,
)
from backend.modules.project_branches.merge import claim_branch_run, execute_branch_run
from backend.modules.project_branches.merge_layered_flip import per_change_entries
from backend.modules.project_branches.merge_tombstones import prepare_absent_graph_deletions


def _commit(session, project, count):
    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name=f"Tombstones {uuid.uuid4()}"
    )
    commit = ProjectBranchCommit(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        message="Deleted graph records",
        tree_fingerprint="a" * 64,
        seq=1,
    )
    session.add_all([branch, commit])
    session.flush()
    session.execute(
        text("""
        INSERT INTO project_branch_commit_entries
          (id,tenant_id,project_id,branch_id,commit_id,resource_kind,resource_id,
           logical_resource_id,display_name,change_type,fingerprint,details,created_at,updated_at)
        SELECT gen_random_uuid(),:tenant,:project,:branch,:commit,'relationship',id,id,
               'Deleted ' || n,'deleted',repeat('a',64),'{}',now(),now()
        FROM (SELECT gen_random_uuid() AS id,n FROM generate_series(1,:count) n) identities
    """),
        dict(
            tenant=project.tenant_id,
            project=project.id,
            branch=branch.id,
            commit=commit.id,
            count=count,
        ),
    )
    return branch, commit


def test_absent_tombstones_stay_in_database_and_audit_reconstructs_exact_set(db_session, project):
    branch, commit = _commit(db_session, project, 100_000)
    entry_id, resource_id = db_session.execute(
        text("""
        SELECT id,resource_id FROM project_branch_commit_entries WHERE commit_id=:commit LIMIT 1
    """),
        {"commit": commit.id},
    ).one()
    endpoints = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Endpoint {i}",
        )
        for i in range(2)
    ]
    db_session.add_all(endpoints)
    db_session.flush()
    relationship = EntityRelationship(
        id=resource_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=endpoints[0].id,
        to_entity_id=endpoints[1].id,
        relationship_type="knows",
    )
    db_session.add(relationship)
    db_session.flush()
    db_session.execute(text("SET LOCAL statement_timeout='10s'"))
    tracemalloc.start()
    started = perf_counter()
    try:
        audit = prepare_absent_graph_deletions(db_session, branch, commit)
        entries = per_change_entries(db_session, commit, set())
        _, peak = tracemalloc.get_traced_memory()
        assert peak < 8 * 1024 * 1024, peak
        print(f"100000 tombstones: {perf_counter() - started:.3f}s, peak Python bytes={peak}")
    finally:
        tracemalloc.stop()
    assert audit == {
        "count": 99_999,
        "commit_id": str(commit.id),
        "selection": "stable_graph_tombstones_except_entry_ids",
        "except_entry_ids": [str(entry_id)],
    }
    assert len(entries) == 1
    assert entries[0].resource_id == resource_id
    # Persisted commit + complete complement exactly equals the temporary decision set.
    differences = db_session.scalar(
        text("""
        WITH reconstructed AS (
            SELECT id FROM project_branch_commit_entries
            WHERE commit_id=:commit AND resource_kind IN ('entity','relationship')
              AND change_type='deleted' AND resource_id=logical_resource_id
              AND NOT (id=ANY(CAST(:exceptions AS uuid[])))
        ), difference AS (
            (SELECT id FROM reconstructed
             EXCEPT SELECT id FROM pg_temp._branch_merge_absent_deletions)
            UNION ALL
            (SELECT id FROM pg_temp._branch_merge_absent_deletions
             EXCEPT SELECT id FROM reconstructed)
        ) SELECT count(*) FROM difference
    """),
        {"commit": commit.id, "exceptions": audit["except_entry_ids"]},
    )
    assert differences == 0
    # The decisions are read-only with respect to Main and the immutable source.
    assert db_session.get(EntityRelationship, resource_id) is not None
    assert (
        db_session.scalar(
            text("SELECT count(*) FROM project_branch_commit_entries WHERE commit_id=:id"),
            {"id": commit.id},
        )
        == 100_000
    )


def test_workset_rebuild_and_commit_scope(db_session, project):
    branch, first = _commit(db_session, project, 7)
    other, second = _commit(db_session, project, 2)
    with pytest.raises(ValueError, match="belong"):
        prepare_absent_graph_deletions(db_session, branch, second)
    assert prepare_absent_graph_deletions(db_session, branch, first)["count"] == 7
    assert prepare_absent_graph_deletions(db_session, other, second)["count"] == 2
    assert len(per_change_entries(db_session, first, set())) == 7
    assert per_change_entries(db_session, second, set()) == []


@pytest.mark.parametrize("field", ["branch_id", "project_id", "tenant_id"])
def test_manifest_rejects_cross_scope_commit_before_any_sql(db_session, project, field):
    branch, commit = _commit(db_session, project, 1)
    values = dict(
        id=commit.id, branch_id=branch.id, project_id=branch.project_id, tenant_id=branch.tenant_id
    )
    values[field] = uuid.uuid4()
    with pytest.raises(ValueError, match="belong"):
        prepare_absent_graph_deletions(db_session, branch, SimpleNamespace(**values))


def test_overlay_tombstones_are_not_silently_skipped(db_session, project):
    branch, commit = _commit(db_session, project, 1)
    db_session.execute(
        text("""
        UPDATE project_branch_commit_entries SET logical_resource_id=:logical
        WHERE commit_id=:commit
    """),
        {"logical": uuid.uuid4(), "commit": commit.id},
    )
    assert prepare_absent_graph_deletions(db_session, branch, commit) == {"count": 0}
    assert len(per_change_entries(db_session, commit, set())) == 1


def test_merge_records_exact_absent_manifest_without_per_record_promotion(
    db_session,
    project,
    monkeypatch,
):
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Absent merge")
    db_session.add(branch)
    db_session.flush()
    with project_branch_scope(branch.id):
        change = record_branch_change(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            resource_kind="relationship",
            resource_id=uuid.uuid4(),
            display_name="Previously deleted",
            change_type="deleted",
        )
    set_change_staged(db_session, branch=branch, change_id=change.id, staged=True, actor_id=None)
    commit = commit_staged_changes(db_session, branch=branch, actor_id=None, message="Delete")
    run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
    db_session.commit()
    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    for function in ("promote_change", "bind_branch_merge_change_provenance"):
        monkeypatch.setattr(
            f"backend.modules.project_branches.merge_layered_flip.{function}",
            lambda *args, **kwargs: pytest.fail("no-op entered per-record promotion"),
        )
    monkeypatch.setattr(
        "backend.modules.project_branches.branch_checks_bulk_graph._already_absent_graph_deletions",
        lambda *args, **kwargs: pytest.fail("worker hydrated absent conflict objects"),
    )
    report = execute_branch_run(db_session, run=claimed)
    assert report["checks"]["ready"] is True
    assert report["skipped_already_absent"] == {
        "count": 1,
        "commit_id": str(commit.id),
        "selection": "stable_graph_tombstones_except_entry_ids",
        "except_entry_ids": [],
    }
    assert report["promoted"] == {}
    assert branch.archived_at is None
    db_session.expire_all()
    assert claimed.report["skipped_already_absent"] == report["skipped_already_absent"]


def test_mixed_merge_still_deletes_existing_main_target(db_session, project):
    branch, commit = _commit(db_session, project, 2)
    entry_id, resource_id = db_session.execute(
        text(
            "SELECT id,resource_id FROM project_branch_commit_entries WHERE commit_id=:id LIMIT 1"
        ),
        {"id": commit.id},
    ).one()
    endpoints = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Live {i}",
        )
        for i in range(2)
    ]
    db_session.add_all(endpoints)
    db_session.flush()
    db_session.add(
        EntityRelationship(
            id=resource_id,
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=endpoints[0].id,
            to_entity_id=endpoints[1].id,
            relationship_type="knows",
        )
    )
    db_session.flush()
    db_session.execute(
        text("""
        INSERT INTO project_branch_changes
        (id,tenant_id,project_id,branch_id,resource_kind,resource_id,logical_resource_id,
         display_name,change_type,after_fingerprint,committed_fingerprint,details,created_at,updated_at)
        SELECT gen_random_uuid(),tenant_id,project_id,branch_id,resource_kind,resource_id,
               logical_resource_id,display_name,change_type,fingerprint,fingerprint,'{}',now(),now()
        FROM project_branch_commit_entries WHERE commit_id=:id
    """),
        {"id": commit.id},
    )
    run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
    db_session.commit()
    claimed = claim_branch_run(db_session, run_id=run.id)
    report = execute_branch_run(db_session, run=claimed)
    assert report["promoted"] == {"relationship": 1}
    assert report["skipped_already_absent"]["count"] == 1
    assert report["skipped_already_absent"]["except_entry_ids"] == [str(entry_id)]
    db_session.expire_all()
    assert db_session.get(EntityRelationship, resource_id) is None
    assert db_session.get(ProjectBranchCommit, commit.id) is not None
