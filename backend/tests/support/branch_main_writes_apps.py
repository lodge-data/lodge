"""Branch write case for the partial app workspace PATCH.

A changed-files-only update of a Main-owned app on a branch must fork the app
into a branch working copy, leave Main's files and revision as they were, and
let a second partial update reuse the fork.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.modules.app_workspaces.service import create_app_workspace
from backend.tests.support.branch_main_writes import BranchWriteCase, main_row


def _seed_app(session: Session, project: Project, user: User) -> dict[str, Any]:
    app = create_app_workspace(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=user.id,
        name="Partial app",
    )
    session.commit()
    session.refresh(app)
    return {
        "project": project,
        "app": app,
        "app_files": dict(app.source_files),
        "app_revision": app.revision,
    }


def _partial_patch_request(context: dict[str, Any], attempt: int):
    # Attempt 1 forks Main's app (revision 1) and deletes a file; attempt 2 edits
    # the fork (revision 2) with a changed-files-only upsert.
    body: dict[str, Any] = {
        "expected_revision": attempt,
        "files_upsert": {"src/App.tsx": f"export default () => <main>Branch {attempt}</main>;\n"},
    }
    if attempt == 1:
        body["delete_paths"] = ["src/styles.css"]
    return ("PATCH", f"/api/app-workspaces/{context['app'].id}", body)


def _app_main_unchanged(session: Session, context: dict[str, Any]) -> None:
    row = main_row(session, AppWorkspace, context["app"].id)
    assert row.source_files == context["app_files"]
    assert row.revision == context["app_revision"]


APP_CASES: tuple[BranchWriteCase, ...] = (
    BranchWriteCase(
        "PATCH /api/app-workspaces/{id} (changed files only)",
        _seed_app,
        _partial_patch_request,
        _app_main_unchanged,
    ),
)

__all__ = ["APP_CASES"]
