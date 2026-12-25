"""A branch commit must freeze the entity type content it will promote."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types import create_type_definition, update_type_definition
from backend.modules.ontology.relationship_types.crud import (
    create_relationship_type,
    update_relationship_type,
)
from backend.modules.project_branches.branch_checks_bulk_graph import bulk_graph_branch_checks
from backend.modules.project_branches.branch_checks_regular import branch_checks_in_scope
from backend.modules.project_branches.branch_rebase_bulk import rebase_selected_changes
from backend.modules.project_branches.branches import (
    commit_staged_changes,
    enqueue_branch_run,
    latest_branch_commit,
    set_change_staged,
)
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.modules.project_branches.type_content_integrity import changed_type_names

pytestmark = pytest.mark.integration


def _change(session: Session, branch: ProjectBranch, resource_id):
    return session.exec(
        select(ProjectBranchChange).where(
            ProjectBranchChange.branch_id == branch.id,
            ProjectBranchChange.resource_id == resource_id,
            ProjectBranchChange.resource_kind == "entity_type",
        )
    ).one()


def _commit(session: Session, branch: ProjectBranch, change: ProjectBranchChange):
    set_change_staged(session, branch=branch, change_id=change.id, staged=True, actor_id=None)
    commit = commit_staged_changes(session, branch=branch, actor_id=None, message="Review type")
    session.commit()
    return commit


def _content_check(session: Session, branch: ProjectBranch, *, bulk: bool = False):
    if bulk:
        commit = latest_branch_commit(session, branch)
        assert commit is not None
        report, _ = bulk_graph_branch_checks(session, branch=branch, commit=commit, open_runs=[])
    else:
        report, _ = branch_checks_in_scope(session, branch)
    return next(item for item in report["checks"] if item["name"] == "schema_type_content")


def test_type_edits_are_recorded_after_commit_and_only_reviewed_content_merges(
    db_session: Session, project: Project
) -> None:
    main = create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="widget",
        display_name="Widget",
    )
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Type review")
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        working = update_type_definition(db_session, type_id=main.id, description="First version")
        assert working is not None
        db_session.commit()
        change = _change(db_session, branch, working.id)
        assert change.details["row_fingerprint"] == scoped_object_fingerprint(working)
        first = _commit(db_session, branch, change)
        assert _content_check(db_session, branch)["status"] == "passed"

        # Editing the same copy must invalidate the committed tree.
        update_type_definition(
            db_session,
            type_id=working.id,
            properties=[{"name": "image_url", "type": "url", "temporal": False}],
        )
        db_session.commit()
        db_session.refresh(change)
        assert change.after_fingerprint != change.committed_fingerprint
        assert _content_check(db_session, branch)["status"] == "failed"
        second = _commit(db_session, branch, change)
        assert second.id != first.id
        assert _content_check(db_session, branch)["status"] == "passed"
        # A direct ORM writer also records the content through the branch guard.
        working.description = "Direct branch edit"
        db_session.add(working)
        db_session.commit()
        db_session.refresh(change)
        assert change.details["row_fingerprint"] == scoped_object_fingerprint(working)
        assert _content_check(db_session, branch)["status"] == "failed"
        _commit(db_session, branch, change)
        assert _content_check(db_session, branch)["status"] == "passed"

    run = enqueue_branch_run(db_session, branch=branch, action="merge", actor_id=None)
    claimed = claim_branch_run(db_session, run_id=run.id)
    assert claimed is not None
    report = execute_branch_run(db_session, run=claimed)
    complete_branch_run(db_session, run=claimed, lease_token=claimed.lease_token, report=report)
    db_session.refresh(main)
    assert any(prop["name"] == "image_url" for prop in main.properties)
    assert main.description == "Direct branch edit"


def test_legacy_fingerprint_requires_review_before_merge(
    db_session: Session, project: Project
) -> None:
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Legacy type")
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        row = create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="branch_widget",
            display_name="Branch widget",
        )
        db_session.commit()
        change = _change(db_session, branch, row.id)
        commit = _commit(db_session, branch, change)
        assert _content_check(db_session, branch)["status"] == "passed"
        assert _content_check(db_session, branch, bulk=True)["status"] == "passed"
        foreign_tenant = SimpleNamespace(
            id=branch.id, project_id=branch.project_id, tenant_id=uuid4()
        )
        entry = SimpleNamespace(
            resource_kind="entity_type",
            change_type="created",
            resource_id=row.id,
            display_name=row.display_name,
            fingerprint=change.after_fingerprint,
            details={"row_fingerprint": scoped_object_fingerprint(row)},
        )
        assert changed_type_names(db_session, foreign_tenant, [entry]) == [row.display_name]
        # Reproduce an old ledger hash that agrees with the commit but is not a content hash.
        old_hash = "a" * 64
        db_session.execute(
            text(
                "UPDATE project_branch_commit_entries SET fingerprint=:hash, "
                "details=details - 'row_fingerprint' WHERE commit_id=:id"
            ),
            {"hash": old_hash, "id": commit.id},
        )
        db_session.execute(
            text(
                "UPDATE project_branch_changes SET after_fingerprint=:hash, "
                "committed_fingerprint=:hash WHERE id=:id"
            ),
            {"hash": old_hash, "id": change.id},
        )
        db_session.commit()
        db_session.expire_all()
        assert _content_check(db_session, branch)["status"] == "failed"
        assert _content_check(db_session, branch, bulk=True)["status"] == "failed"
        # A deliberate re-save and new commit records the actual reviewed content.
        update_type_definition(db_session, type_id=row.id, display_name=row.display_name)
        db_session.commit()
        change = _change(db_session, branch, row.id)
        assert change.after_fingerprint != old_hash
        _commit(db_session, branch, change)
        assert _content_check(db_session, branch)["status"] == "passed"


def test_relationship_type_edit_invalidates_its_commit(
    db_session: Session, project: Project
) -> None:
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Link review")
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        row = create_relationship_type(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="widget_link",
            display_name="Widget link",
            from_entity_type="*",
            to_entity_type="*",
            cardinality="many_to_many",
        )
        db_session.commit()
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_id == row.id,
                ProjectBranchChange.resource_kind == "relationship_type",
            )
        ).one()
        assert change.details["row_fingerprint"] == scoped_object_fingerprint(row)
        _commit(db_session, branch, change)
        assert _content_check(db_session, branch, bulk=True)["status"] == "passed"
        update_relationship_type(db_session, type_id=row.id, cardinality="many_to_one")
        db_session.commit()
        db_session.refresh(change)
        assert change.after_fingerprint != change.committed_fingerprint
        assert _content_check(db_session, branch)["status"] == "failed"
        assert _content_check(db_session, branch, bulk=True)["status"] == "failed"
        _commit(db_session, branch, change)
        assert _content_check(db_session, branch)["status"] == "passed"


def test_reviewed_field_rebase_can_be_recommitted_when_type_content_stays_the_same(
    db_session: Session, project: Project
) -> None:
    main = create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="rebase_widget",
        display_name="Rebase widget",
        description="Base",
    )
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Type rebase")
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        working = update_type_definition(db_session, type_id=main.id, description="Branch")
        assert working is not None
        db_session.commit()
        change = _change(db_session, branch, working.id)
        commit = _commit(db_session, branch, change)
        old_content = scoped_object_fingerprint(working)
    update_type_definition(db_session, type_id=main.id, description="Main")
    db_session.commit()
    main_fingerprint = scoped_object_fingerprint(main)
    branch.status = "merging"
    db_session.add(branch)
    db_session.commit()
    db_session.info["allow_project_branch_promotion"] = True
    try:
        with project_branch_scope(branch.id):
            result = rebase_selected_changes(
                db_session,
                branch=branch,
                expected_commit_id=commit.id,
                change_ids=[change.id],
                resolutions={
                    change.id: {
                        "keep": "branch",
                        "main_fingerprint": main_fingerprint,
                        "field:/description": "branch",
                    }
                },
                actor_id=None,
                checkpoint=lambda: None,
                progress=lambda *_: None,
            )
            assert result["resources"][0]["rebased"] is True
            db_session.commit()
    finally:
        db_session.info.pop("allow_project_branch_promotion", None)
    branch.status = "active"
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        db_session.refresh(change)
        db_session.refresh(working)
        assert working.description == "Branch"
        assert scoped_object_fingerprint(working) == old_content
        assert change.details["row_fingerprint"] == old_content
        assert change.after_fingerprint != change.committed_fingerprint
        _commit(db_session, branch, change)
        assert _content_check(db_session, branch)["status"] == "passed"
