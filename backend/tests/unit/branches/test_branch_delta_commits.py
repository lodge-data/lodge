"""Delta commits: every reader sees the tree a full snapshot would hold, at O(change) cost."""

from __future__ import annotations

import random
import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session, select

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_commit_bulk import commit_staged_changes
from backend.modules.project_branches.branch_revert_bulk import revert_selected_changes
from backend.modules.project_branches.branch_revert_inline import revert_committed_changes
from backend.modules.project_branches.branches import list_commit_entries
from backend.modules.project_branches.commit_delta import TreeState
from backend.modules.project_branches.commit_tree import commit_tree, tree_sql

pytestmark = pytest.mark.integration

Key = tuple[str, uuid.UUID]


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name=str(uuid.uuid4())
    )
    session.add(branch)
    session.flush()
    return branch


def _stage(session: Session, branch: ProjectBranch, key: Key, fingerprint: str, kind: str) -> None:
    with project_branch_scope(branch.id):
        change = session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_kind == key[0],
                ProjectBranchChange.resource_id == key[1],
            )
        ).first()
        if change is None:
            change = ProjectBranchChange(
                tenant_id=branch.tenant_id,
                project_id=branch.project_id,
                branch_id=branch.id,
                resource_kind=key[0],
                resource_id=key[1],
                logical_resource_id=key[1],
                display_name=f"{key[0]} {key[1].int % 1000}",
            )
        change.change_type = kind
        change.after_fingerprint = fingerprint
        change.staged_fingerprint = fingerprint
        change.staged = True
        change.details = {"fingerprint": fingerprint}
        session.add(change)
        session.flush()


def _changes(session: Session, branch: ProjectBranch, keys: list[Key]) -> list[ProjectBranchChange]:
    return [
        session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_kind == kind,
                ProjectBranchChange.resource_id == resource,
            )
        ).one()
        for kind, resource in keys
    ]


def _snapshot_base(session: Session, branch: ProjectBranch, tree: dict[Key, str]) -> None:
    """A format 1 commit as every commit before delta commits was written."""

    commit = ProjectBranchCommit(
        tenant_id=branch.tenant_id,
        project_id=branch.project_id,
        branch_id=branch.id,
        message="Snapshot",
        tree_fingerprint="a" * 64,
        seq=1,
    )
    session.add(commit)
    session.flush()
    session.execute(
        text(
            """
            INSERT INTO project_branch_commit_entries
              (id, tenant_id, project_id, branch_id, commit_id, resource_kind, resource_id,
               logical_resource_id, display_name, change_type, fingerprint, details,
               created_at, updated_at)
            SELECT gen_random_uuid(), :tenant, :project, :branch, :commit, kind, resource,
                   resource, 'Snapshot entry', 'created', fingerprint, '{}', now(), now()
              FROM unnest(CAST(:kinds AS text[]), CAST(:ids AS uuid[]),
                          CAST(:fingerprints AS text[])) AS t(kind, resource, fingerprint)
            """
        ),
        {
            "tenant": branch.tenant_id,
            "project": branch.project_id,
            "branch": branch.id,
            "commit": commit.id,
            "kinds": [kind for kind, _ in tree],
            "ids": [resource for _, resource in tree],
            "fingerprints": list(tree.values()),
        },
    )
    with project_branch_scope(branch.id):
        session.execute(
            text(
                """
                INSERT INTO project_branch_changes
                  (id, tenant_id, project_id, branch_id, resource_kind, resource_id,
                   logical_resource_id, display_name, change_type, after_fingerprint,
                   committed_fingerprint, staged, details, created_at, updated_at)
                SELECT gen_random_uuid(), :tenant, :project, :branch, kind, resource, resource,
                       'Snapshot entry', 'created', fingerprint, fingerprint, false, '{}',
                       now(), now()
                  FROM unnest(CAST(:kinds AS text[]), CAST(:ids AS uuid[]),
                              CAST(:fingerprints AS text[])) AS t(kind, resource, fingerprint)
                """
            ),
            {
                "tenant": branch.tenant_id,
                "project": branch.project_id,
                "branch": branch.id,
                "kinds": [kind for kind, _ in tree],
                "ids": [resource for _, resource in tree],
                "fingerprints": list(tree.values()),
            },
        )


def _hash(tree: dict[Key, str]) -> str:
    state = TreeState()
    state.add((kind, resource, fingerprint) for (kind, resource), fingerprint in tree.items())
    return state.fingerprint


def _assert_tree(session: Session, commit: ProjectBranchCommit, expected: dict[Key, str]) -> None:
    columns = ("resource_kind", "resource_id", "fingerprint")
    rows = commit_tree(session, commit, columns=columns)
    assert len(rows) == len({(k, r) for k, r, _ in rows}), "a resource appears twice"
    assert {(k, r): f for k, r, f in rows} == expected
    relation, params = tree_sql(commit)
    raw = session.execute(
        text(f"SELECT resource_kind, resource_id, fingerprint FROM {relation} AS entry"), params
    ).all()
    assert sorted(tuple(row) for row in raw) == sorted(rows)
    # A keyset walk in small pages returns the same tree.
    paged: list = []
    while page := commit_tree(
        session,
        commit,
        columns=columns,
        after_key=paged[-1][:2] if paged else None,
        limit=max(3, len(expected) // 4),
    ):
        paged.extend(page)
    assert paged == rows
    if commit.format == 2:
        assert commit.entry_count == len(expected)
        assert commit.tree_fingerprint == _hash(expected)


@pytest.mark.parametrize("snapshot_base", [False, True])
def test_delta_trees_equal_full_snapshots_through_every_operation(
    db_session: Session, project: Project, snapshot_base: bool
) -> None:
    rng = random.Random(4376)
    branch = _branch(db_session, project)
    keys: list[Key] = [
        ("entity" if index % 3 else "relationship", uuid.UUID(int=index + 1)) for index in range(30)
    ]
    model: dict[Key, str] = {}
    history: list[tuple[ProjectBranchCommit, dict[Key, str]]] = []
    version = 0

    def fingerprint() -> str:
        nonlocal version
        version += 1
        return f"{version:064x}"

    if snapshot_base:
        model = {key: fingerprint() for key in keys[:12]}
        _snapshot_base(db_session, branch, model)
        history.append(
            (
                db_session.exec(
                    select(ProjectBranchCommit).where(ProjectBranchCommit.branch_id == branch.id)
                ).one(),
                dict(model),
            )
        )

    def commit(selected: list[Key], deleted: set[Key] = frozenset()) -> None:
        for key in selected:
            value = fingerprint()
            _stage(db_session, branch, key, value, "deleted" if key in deleted else "updated")
            model[key] = value
        head = commit_staged_changes(
            db_session, branch=branch, actor_id=None, message=f"Commit {len(history)}"
        )
        history.append((head, dict(model)))

    def exclude(selected: list[Key]) -> None:
        head = history[-1][0]
        branch.status = "merging"
        db_session.add(branch)
        with project_branch_scope(branch.id):
            report = revert_selected_changes(
                db_session,
                branch=branch,
                expected_commit_id=head.id,
                change_ids=[change.id for change in _changes(db_session, branch, selected)],
                actor_id=None,
                message="Exclude",
                checkpoint=lambda: None,
                progress=lambda *_: None,
            )
        branch.status = "active"
        db_session.add(branch)
        for key in selected:
            del model[key]
        successor = db_session.get(ProjectBranchCommit, uuid.UUID(report["commit_id"]))
        assert successor is not None and report["promotes"] == len(model)
        history.append((successor, dict(model)))

    def check() -> None:
        for commit_row, expected in history:
            _assert_tree(db_session, commit_row, expected)
        assert [c.seq for c, _ in history] == list(range(1, len(history) + 1))

    commit(keys[:10])
    check()
    for round_number in range(6):
        present = sorted(model)
        absent = [key for key in keys if key not in model]
        updates = rng.sample(present, min(3, len(present)))
        creates = rng.sample(absent, min(2, len(absent)))
        commit(updates + creates, deleted={updates[0]})
        check()
        excluded = rng.sample(sorted(model), 2)
        exclude(excluded)
        check()
        # Re-stage an excluded resource without changing it: it returns.
        _stage(db_session, branch, excluded[0], history[-2][1][excluded[0]], "updated")
        model[excluded[0]] = history[-2][1][excluded[0]]
        history.append(
            (
                commit_staged_changes(db_session, branch=branch, actor_id=None, message="Again"),
                dict(model),
            )
        )
        check()
        if round_number % 2:
            gone = rng.choice(sorted(model))
            with project_branch_scope(branch.id):
                result = revert_committed_changes(
                    db_session,
                    branch=branch,
                    actor_id=None,
                    message="Inline",
                    changes=_changes(db_session, branch, [gone]),
                )
            del model[gone]
            history.append((result["commit"], dict(model)))
            check()

    # Reverting the head commit removes exactly what it introduced.
    commit(rng.sample(sorted(model), 2) + [key for key in keys if key not in model][:1])
    introduced = {key for key, value in history[-1][1].items() if history[-2][1].get(key) != value}
    with project_branch_scope(branch.id):
        result = revert_committed_changes(
            db_session,
            branch=branch,
            actor_id=None,
            message="Revert head",
            commit=history[-1][0],
        )
    for key in introduced:
        del model[key]
    history.append((result["commit"], dict(model)))
    check()

    head = history[-1][0]
    assert {
        (kind, resource_id): fingerprint
        for kind, resource_id, fingerprint in commit_tree(
            db_session, head, columns=["resource_kind", "resource_id", "fingerprint"]
        )
    } == model
    assert len(list_commit_entries(db_session, head)) == len(model)
    if snapshot_base:
        # The snapshot itself is still read as it was written.
        _assert_tree(db_session, history[0][0], history[0][1])
        assert all(c.base_commit_id == history[0][0].id for c, _ in history[1:])


def _capture(session: Session):
    statements: list[str] = []

    def capture(_connection, cursor, statement, parameters, _context, many):
        if "project_branch_commit_entries" in statement and not many:
            statements.append(cursor.mogrify(statement, parameters).decode())

    return statements, capture


@pytest.mark.parametrize("snapshot_base", [False, True])
def test_two_change_commit_on_a_large_tree_writes_two_rows_without_scanning_it(
    db_session: Session, project: Project, snapshot_base: bool
) -> None:
    branch = _branch(db_session, project)
    size = 20_000
    tree = {("entity", uuid.UUID(int=index + 1)): f"{index:064x}" for index in range(size)}
    if snapshot_base:
        _snapshot_base(db_session, branch, tree)
    else:
        with project_branch_scope(branch.id):
            db_session.execute(
                text(
                    """
                    INSERT INTO project_branch_changes
                      (id, tenant_id, project_id, branch_id, resource_kind, resource_id,
                       logical_resource_id, display_name, change_type, after_fingerprint,
                       staged_fingerprint, staged, details, created_at, updated_at)
                    SELECT gen_random_uuid(), :tenant, :project, :branch, 'entity', id, id,
                           'Large', 'created', fingerprint, fingerprint, true, '{}', now(), now()
                      FROM unnest(CAST(:ids AS uuid[]), CAST(:fingerprints AS text[]))
                           AS t(id, fingerprint)
                    """
                ),
                {
                    "tenant": branch.tenant_id,
                    "project": branch.project_id,
                    "branch": branch.id,
                    "ids": [resource for _, resource in tree],
                    "fingerprints": list(tree.values()),
                },
            )
        commit_staged_changes(db_session, branch=branch, actor_id=None, message="Large")
    # The first delta over a snapshot hashes the snapshot once; later ones do not.
    changed = ("entity", uuid.UUID(int=1))
    _stage(db_session, branch, changed, "f" * 64, "updated")
    tree[changed] = "f" * 64
    parent = commit_staged_changes(db_session, branch=branch, actor_id=None, message="Bridge")
    analyze_table(db_session, "project_branch_commit_entries")
    analyze_table(db_session, "project_branch_changes")

    replaced = ("entity", uuid.UUID(int=size // 2))
    added = ("entity", uuid.uuid4())
    _stage(db_session, branch, replaced, "e" * 64, "updated")
    _stage(db_session, branch, added, "d" * 64, "created")
    tree[replaced] = "e" * 64
    tree[added] = "d" * 64
    statements, capture = _capture(db_session)
    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", capture)
    try:
        commit = commit_staged_changes(db_session, branch=branch, actor_id=None, message="Two")
    finally:
        event.remove(bind, "before_cursor_execute", capture)

    assert commit.parent_commit_id == parent.id
    written, superseded = db_session.execute(
        text(
            """
            SELECT count(*) FILTER (WHERE commit_id = :commit),
                   count(*) FILTER (WHERE superseded_seq = :seq)
              FROM project_branch_commit_entries WHERE branch_id = :branch
            """
        ),
        {"commit": commit.id, "seq": commit.seq, "branch": branch.id},
    ).one()
    assert (written, superseded) == (2, 1)
    assert commit.entry_count == size + 1
    assert commit.tree_fingerprint == _hash(tree)
    assert statements, "the commit touched no entries"
    for statement in statements:
        plan = "\n".join(db_session.connection().exec_driver_sql(f"EXPLAIN {statement}").scalars())
        assert "Seq Scan on project_branch_commit_entries" not in plan, (statement, plan)
        # Delta rows are found through the delta index, never by walking the
        # branch's (snapshot-sized) branch_id index.
        assert "ix_project_branch_commit_entries_environment_id" not in plan, (statement, plan)
    _assert_tree(db_session, commit, tree)
