"""An unchanged Main name must not prevent an app update from merging."""

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.service import update_app_workspace
from backend.tests.integration.branches.branch_merge_helpers import commit_kinds, merge, new_branch

pytestmark = pytest.mark.integration


def app(project: Project, name: str, contents: str) -> AppWorkspace:
    return AppWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        source_files={"src/main.tsx": "import './App';", "src/App.tsx": contents},
    )


def test_update_preserves_existing_duplicate_names_and_both_apps(
    db_session: Session, project: Project
):
    original = app(project, "Shared name", "before")
    duplicate = app(project, "Shared name", "other")
    db_session.add_all([original, duplicate])
    db_session.commit()
    original_id, duplicate_id = original.id, duplicate.id
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        update_app_workspace(
            db_session,
            workspace=original,
            actor_id=project.owner_id,
            expected_revision=1,
            source_files={"src/main.tsx": "import './App';", "src/App.tsx": "updated"},
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_USER_DIRECT, user_id=project.owner_id
            ),
        )
        db_session.commit()
    commit_kinds(db_session, branch, {"app_workspace"})
    merge(db_session, branch)
    assert db_session.get(AppWorkspace, original_id).source_files["src/App.tsx"] == "updated"
    assert db_session.get(AppWorkspace, duplicate_id).source_files["src/App.tsx"] == "other"


def test_renaming_an_app_to_another_main_name_still_fails(db_session: Session, project: Project):
    original = app(project, "Original", "before")
    db_session.add_all([original, app(project, "Taken", "other")])
    db_session.commit()
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        update_app_workspace(
            db_session, workspace=original, actor_id=None, expected_revision=1, name="Taken"
        )
        db_session.commit()
    commit_kinds(db_session, branch, {"app_workspace"})
    with pytest.raises(ValueError, match="no_live_name_conflicts"):
        merge(db_session, branch)


def test_creating_an_app_with_a_taken_main_name_still_fails(db_session: Session, project: Project):
    db_session.add(app(project, "Taken", "existing"))
    db_session.commit()
    branch = new_branch(db_session, project)
    with project_branch_scope(branch.id):
        db_session.add(app(project, "Taken", "new"))
        db_session.commit()
    commit_kinds(db_session, branch, {"app_workspace"})
    with pytest.raises(ValueError, match="no_live_name_conflicts"):
        merge(db_session, branch)
