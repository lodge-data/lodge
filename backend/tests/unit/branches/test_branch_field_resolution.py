"""Exercise field choices through the real selected-rebase transaction."""

import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.models.projects.projects import Project
from backend.modules.project_branches.branch_rebase_bulk import rebase_selected_changes
from backend.modules.project_branches.copy_on_write import ensure_working_copy


@pytest.mark.parametrize(
    "mode", ["resolve", "stale_main", "stale_branch", "unknown", "scope", "deleted", "cancel"]
)
@pytest.mark.parametrize("relationship", [False, True])
def test_selected_field_resolution(
    db_session: Session, project: Project, mode: str, relationship: bool
):
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="Field selection"
    )
    main = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="org",
        canonical_name="Original",
        properties={"score": 1},
    )
    db_session.add(branch)
    db_session.add(main)
    db_session.commit()
    kind = "relationship" if relationship else "entity"
    column = "to_entity_id" if relationship else "canonical_name"
    if relationship:
        team = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="org",
            canonical_name="Team",
        )
        db_session.add(team)
        db_session.commit()
        original = main.id
        preferred = team.id
        main = EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=original,
            to_entity_id=original,
            relationship_type="member_of",
            properties={"score": 1},
        )
        db_session.add(main)
        db_session.commit()
    else:
        original, preferred = "Original", "Main name"
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(db_session, main, resource_kind=kind, display_name="Original")
        working.properties = {"score": 1, "evidence": ["source"]}
        db_session.add(working)
        db_session.commit()
        working_id = working.id
    setattr(main, column, preferred)
    main.properties = {"score": 2, "independent": 3}
    db_session.add(main)
    db_session.commit()
    change = db_session.exec(
        select(ProjectBranchChange).where(
            ProjectBranchChange.branch_id == branch.id,
            ProjectBranchChange.resource_id == working_id,
        )
    ).one()
    change.details = {"source": "branch_write_guard"}
    with selected_branch_scope(branch.id):
        db_session.refresh(working)
        fingerprint = scoped_object_fingerprint(working)
    change.after_fingerprint = fingerprint
    change.committed_fingerprint = fingerprint
    if mode == "deleted":
        change.change_type = "deleted"
    parent = ProjectBranchCommit(
        project_id=project.id,
        tenant_id=project.tenant_id,
        branch_id=branch.id,
        message="Reviewed",
        tree_fingerprint="a" * 64,
        seq=1,
    )
    db_session.add(parent)
    db_session.flush()
    entry = ProjectBranchCommitEntry(
        commit_id=parent.id,
        branch_id=branch.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        resource_kind=kind,
        resource_id=working_id,
        logical_resource_id=main.id,
        display_name="Original",
        change_type=change.change_type,
        fingerprint=fingerprint,
        details=change.details,
    )
    branch.status = "merging"
    db_session.add(entry)
    db_session.add(change)
    db_session.add(branch)
    db_session.commit()
    choice = {
        "keep": "branch",
        "main_fingerprint": scoped_object_fingerprint(main),
        f"field:/{column}": "main",
        "field:/properties/score": "main",
        "field:/properties/independent": "main",
    }
    if mode == "stale_main":
        choice["main_fingerprint"] = "0" * 64
    if mode == "unknown":
        choice["field:/missing"] = "main"
    if mode == "scope":
        choice["field:/tenant_id"] = "main"
    progress = []

    def checkpoint():
        if mode == "cancel" and progress:
            raise RuntimeError("cancelled")

    db_session.info["allow_project_branch_promotion"] = True
    try:
        with selected_branch_scope(branch.id), db_session.no_autoflush:
            if mode == "stale_branch":
                # Simulate a stale payload with a still-matching ledger.
                db_session.refresh(working)
                working.properties = {"unreviewed": True}
            if mode in {"scope", "cancel"}:
                with pytest.raises(ValueError if mode == "scope" else RuntimeError):
                    rebase_selected_changes(
                        db_session,
                        branch=branch,
                        expected_commit_id=parent.id,
                        change_ids=[change.id],
                        resolutions={change.id: choice},
                        actor_id=None,
                        checkpoint=checkpoint,
                        progress=lambda *p: progress.append(p),
                    )
                db_session.rollback()
            else:
                report = rebase_selected_changes(
                    db_session,
                    branch=branch,
                    expected_commit_id=parent.id,
                    change_ids=[change.id],
                    resolutions={change.id: choice},
                    actor_id=None,
                    checkpoint=checkpoint,
                    progress=lambda *p: progress.append(p),
                )
                row = report["resources"][0]
                assert row["rebased"] == (mode == "resolve")
                if mode == "resolve":
                    assert row["field_choices"][f"/{column}"] == "main"
                    db_session.commit()
                else:
                    assert row["reason"]
                    db_session.rollback()
    finally:
        db_session.info.pop("allow_project_branch_promotion", None)
    db_session.expire_all()
    with selected_branch_scope(branch.id):
        actual = db_session.get(EntityRelationship if relationship else Entity, working_id)
        assert actual.properties == (
            {"score": 2, "independent": 3, "evidence": ["source"]}
            if mode == "resolve"
            else {"score": 1, "evidence": ["source"]}
        )
        assert getattr(actual, column) == (preferred if mode == "resolve" else original)
    assert main.properties == {"score": 2, "independent": 3}
    assert entry.fingerprint == fingerprint
    assert parent.tree_fingerprint == "a" * 64
    if mode == "resolve":
        assert change.details["field_choices"] == {
            key[6:]: value for key, value in choice.items() if key.startswith("field:")
        }
