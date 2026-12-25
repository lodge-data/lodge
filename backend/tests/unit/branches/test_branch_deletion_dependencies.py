"""Deletion closure counts identities once without crossing branch/project scope."""

import uuid

from sqlalchemy import insert

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_check_batches import deletion_dependencies


def test_deletion_dependencies_preserve_identity_scope_and_keeper_counts(db_session, project):
    foreign = Project(tenant_id=project.tenant_id, name="Other", owner_id=project.owner_id)
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Dependencies")
    db_session.add_all([foreign, branch])
    db_session.flush()
    commit = ProjectBranchCommit(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        message="Delete",
        tree_fingerprint="f" * 64,
        seq=1,
    )
    other_commit = ProjectBranchCommit(
        tenant_id=project.tenant_id,
        project_id=project.id,
        branch_id=branch.id,
        message="Other",
        tree_fingerprint="e" * 64,
        seq=2,
    )
    db_session.add_all([commit, other_commit])
    db_session.flush()
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=str(i),
        )
        for i in range(3)
    ]
    db_session.add_all(entities)
    db_session.flush()
    a, b, keeper = [e.id for e in entities]

    def entry(kind, logical, *, resource=None, details=None, target=commit):
        row = ProjectBranchCommitEntry(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch.id,
            commit_id=target.id,
            resource_kind=kind,
            resource_id=resource or uuid.uuid4(),
            logical_resource_id=logical,
            display_name="Deleted",
            change_type="deleted",
            fingerprint="f" * 64,
            details=details or {},
        )
        db_session.add(row)
        return row

    entry("entity", a, details={"dedup_keeper_id": str(keeper), "dedup_keeper_name": "Keeper"})
    entry("entity", a)  # Distinct working copies may share a logical identity.
    entry("entity", b, details={"dedup_keeper_id": str(keeper), "dedup_keeper_name": "Keeper"})
    rows = []
    expected = []
    for left, right, scope, project_id, included in [
        (a, b, None, project.id, True),
        (a, a, None, project.id, True),
        (keeper, a, None, project.id, True),
        (a, keeper, None, project.id, True),
        (keeper, keeper, None, project.id, False),
        (a, b, branch.id, project.id, False),
        (a, b, None, foreign.id, False),
    ]:
        row_id = uuid.uuid4()
        rows.append(
            dict(
                id=row_id,
                tenant_id=project.tenant_id,
                project_id=project_id,
                project_branch_id=scope,
                from_entity_id=left,
                to_entity_id=right,
                relationship_type="links",
            )
        )
        if included:
            expected.append(f"links: {row_id}")
    # A committed relationship is covered even when its working-copy ID differs.
    entry("relationship", rows[0]["id"])
    expected.remove(f"links: {rows[0]['id']}")
    # Another commit cannot satisfy this commit's dependency.
    entry("relationship", rows[1]["id"], target=other_commit)
    db_session.flush()
    db_session.connection().execute(insert(EntityRelationship.__table__), rows)
    expected += ["keeper: Keeper", "keeper: Keeper"]
    count, examples = deletion_dependencies(db_session, branch, commit)
    assert count == len(expected)
    assert examples == sorted(expected)[:5]
    # Keeper coverage uses the resource ID, while relationship coverage uses logical ID.
    entry("entity", keeper, resource=keeper).change_type = "modified"
    db_session.flush()
    assert deletion_dependencies(db_session, branch, commit) == (
        len(expected) - 2,
        sorted(v for v in expected if v.startswith("links:"))[:5],
    )
    assert deletion_dependencies(db_session, branch, None) == (0, [])
