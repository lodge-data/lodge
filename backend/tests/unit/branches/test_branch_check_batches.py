"""Real PostgreSQL coverage for mixed-commit bounded readiness."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import event, insert

from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.modules.project_branches import branch_check_batches as batches
from backend.modules.project_branches.branch_checks import branch_checks_with_conflicts
from backend.modules.project_branches.branch_conflicts import divergence_conflicts, name_conflicts
from backend.modules.project_branches.merge import BranchRunCancelled
from backend.tests.api.branches.test_project_branch_merge import (
    test_graph_copy_on_write_merge_rebases_relationships_and_sidecars as _overlay,
)
from backend.tests.api.branches.test_project_branch_merge import (
    test_merge_promotes_dedup_membership_and_keeps_relationships_readable as _dedup,
)


@pytest.mark.parametrize("scenario", [_dedup, _overlay])
def test_global_references_across_single_entry_batches(db_session, project, monkeypatch, scenario):
    monkeypatch.setattr(batches, "CHECK_BATCH_SIZE", 1)
    scenario(db_session, project)


def test_mixed_commit_bounds_reads_counts_and_cancels(db_session, project):
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Bound checks")
    commit = ProjectBranchCommit(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        message="Large mixed tombstones",
        tree_fingerprint="f" * 64,
        seq=1,
    )
    db_session.add(branch)
    db_session.add(commit)
    db_session.flush()
    count = 2 * batches.CHECK_BATCH_SIZE + 3
    entries = []
    changes = []
    for i in range(count):
        resource_id = uuid.UUID(int=i + 1)
        fields = dict(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch.id,
            resource_kind="relationship",
            resource_id=resource_id,
            logical_resource_id=uuid.uuid4() if i == 0 else resource_id,
            display_name="same name",
            change_type="deleted",
        )
        entries.append(
            ProjectBranchCommitEntry(
                **fields,
                commit_id=commit.id,
                fingerprint="f" * 64,
            )
        )
        changes.append(
            ProjectBranchChange(
                **fields,
                after_fingerprint="a" * 64,
                committed_fingerprint="f" * 64,
            )
        )
    db_session.add_all(entries + changes)
    db_session.flush()
    for row in entries + changes:
        db_session.expunge(row)
    del entries, changes
    statements = []

    def capture(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", capture)
    progress = []
    try:
        report, conflicts = branch_checks_with_conflicts(
            db_session,
            branch,
            publish_progress=lambda *values: progress.append(values),
        )
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert report["committed_count"] == count
    assert len(conflicts) == 1
    assert conflicts[0].reason == "main_diverged"
    stale = next(item for item in report["checks"] if item["name"] == "commit_matches_worktree")
    assert stale["count"] == count
    assert stale["detail"].startswith(str(count))
    assert len(stale["examples"]) == 5
    assert [values[1] for values in progress] == [1000, 2000, count]
    # Entry batches read whole rows. The mapping reference check reads a few columns of
    # the table and mapping entries only.
    reads = [sql for sql in statements if sql.startswith("SELECT commit_tree.tenant_id,")]
    assert len(reads) == 4
    assert all("LIMIT" in sql and "display_name ASC" not in sql for sql in reads)
    assert "project_branch_commit_entries.resource_id) >" in reads[1]
    assert len(db_session.identity_map) < batches.CHECK_BATCH_SIZE
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise BranchRunCancelled()

    with pytest.raises(BranchRunCancelled):
        branch_checks_with_conflicts(db_session, branch, checkpoint=cancel)
    assert calls == 2


def test_overlay_name_and_base_checks_group_database_reads(db_session, project):
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Grouped")
    db_session.add(branch)
    db_session.flush()
    mains = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Person {i}",
            source_locator={"row": i},
        )
        for i in range(201)
    ]
    db_session.add_all(mains)
    db_session.flush()
    copies = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="person",
            canonical_name=row.canonical_name,
            source_locator=row.source_locator,
        )
        for row in mains
    ]
    with project_branch_scope(branch.id):
        db_session.add_all(copies)
        db_session.flush()
    entries = [
        SimpleNamespace(
            resource_kind="entity",
            resource_id=copy.id,
            logical_resource_id=main.id,
            display_name=copy.canonical_name,
            details={"base_fingerprint": scoped_object_fingerprint(main)},
        )
        for main, copy in zip(mains, copies)
    ]
    statements = []

    def capture(_conn, _cursor, sql, _params, _context, _many):
        statements.append(sql)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", capture)
    try:
        with project_branch_scope(branch.id):
            models = {"entity": (Entity, "canonical_name")}
            assert name_conflicts(db_session, branch, entries, models) == []
            assert divergence_conflicts(db_session, branch, entries, models) == []
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert len(statements) <= 4, statements
    mains[0].canonical_name = "Changed in Main"
    db_session.add(mains[0])
    db_session.flush()
    with project_branch_scope(branch.id):
        conflicts = divergence_conflicts(db_session, branch, entries, models)
    assert len(conflicts) == 1
    assert conflicts[0].resource_id == copies[0].id


def test_name_checks_project_only_names_and_preserve_branch_visibility(db_session, project):
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Thin names")
    foreign = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name="Foreign names"
    )
    db_session.add_all([branch, foreign])
    db_session.flush()
    main_id, own_id, foreign_id, missing_id = [uuid.uuid4() for _ in range(4)]
    connection = db_session.connection()
    connection.execute(
        insert(Entity.__table__),
        [
            dict(
                id=row_id,
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=scope,
                entity_type="person",
                canonical_name="Exact name",
                properties={"payload": "x" * 100_000},
            )
            for row_id, scope in [(main_id, None), (own_id, branch.id), (foreign_id, foreign.id)]
        ],
    )
    entries = [
        SimpleNamespace(
            resource_kind="entity",
            resource_id=row_id,
            logical_resource_id=row_id,
            change_type="created",
        )
        for row_id in [main_id, own_id, foreign_id, missing_id]
    ]
    statements = []

    def capture(_conn, _cursor, sql, _params, _context, _many):
        statements.append(sql)

    event.listen(connection, "before_cursor_execute", capture)
    try:
        with project_branch_scope(branch.id):
            conflicts = name_conflicts(
                db_session, branch, entries, {"entity": (Entity, "canonical_name")}
            )
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    assert [item.resource_id for item in conflicts] == [own_id]
    assert conflicts[0].display_name == "Exact name"
    reads = [sql for sql in statements if "FROM entities" in sql]
    # The branch's own names, then one read per owner of Main's rows.
    assert len(reads) == 3
    assert all(
        sql.split("FROM")[0].strip() == "SELECT entities.id, entities.canonical_name"
        for sql in reads
    )
    assert not any(isinstance(row, Entity) for row in db_session.identity_map.values())
