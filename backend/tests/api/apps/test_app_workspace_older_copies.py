"""An out-of-date copy of an app cannot be saved over newer work by accident."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.agent.app_workspace.building_guide import building_guide
from backend.core.agent.app_workspace.control_tool import ControlAppWorkspaceTool
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.api.apps.test_app_workspace_partial_updates import (
    _FILES,
    _app,
    _get,
    _patch,
    _patch_text,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user
from backend.tests.support.acting_person import acting_as

pytestmark = pytest.mark.integration

_WITH_TAB = "import './Signups';\nexport default () => <main>one</main>;\n"


def _add_tab(client: TestClient, app) -> None:
    saved = _patch(
        client,
        app,
        files_upsert={"src/App.tsx": _WITH_TAB, "src/Signups.tsx": "export {};\n"},
    )
    assert saved.status_code == 200, saved.text


def test_a_stale_folder_sent_with_the_current_revision_is_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """A deploy script read the current revision, then uploaded a folder that never had the tab."""
    app = _app(db_session, project)
    _add_tab(admin_client, app)
    stale = {
        "files_upsert": {**_FILES, "src/util.ts": "export const util = 9;\n"},
        "delete_paths": ["src/Signups.tsx"],
    }

    refused = _patch(admin_client, app, revision=2, **stale)

    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert "src/App.tsx (as of revision 1)" in detail
    assert "deletes src/Signups.tsx" in detail
    assert "restore_older_files" in detail
    current = _get(admin_client, app.id)
    assert (current["revision"], current["source_files"]["src/App.tsx"]) == (2, _WITH_TAB)

    whole_tree = _patch(
        admin_client, app, revision=2, source_files=dict(_FILES), replace_source_files=True
    )
    assert whole_tree.status_code == 409, whole_tree.text

    asked_for = _patch(admin_client, app, revision=2, restore_older_files=True, **stale)
    assert asked_for.status_code == 200, asked_for.text
    assert "src/Signups.tsx" not in asked_for.json()["source_files"]


def test_new_work_unchanged_files_and_patches_are_not_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    app = _app(db_session, project)
    _add_tab(admin_client, app)

    # The whole up-to-date folder plus one real change.
    merged = _patch(
        admin_client,
        app,
        revision=2,
        files_upsert={
            **_FILES,
            "src/App.tsx": _WITH_TAB,
            "src/util.ts": "export const util = 2;\n",
        },
    )
    assert merged.status_code == 200, merged.text
    # A patch matches the current text, so undoing with one is deliberate.
    undone = _patch(
        admin_client,
        app,
        revision=3,
        patch=_patch_text("src/util.ts", "export const util = 2;", "export const util = 1;"),
    )
    assert undone.status_code == 200, undone.text


def test_the_app_building_agent_is_held_to_the_same_rule(
    admin_client: TestClient,
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    app = _app(db_session, project)
    _add_tab(admin_client, app)
    tool = ControlAppWorkspaceTool(
        session_factory,
        project.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(app.id),
    )
    stale = {
        "action": "update_files",
        "guide_key": building_guide()["guide_key"],
        "expected_revision": 2,
        "files_upsert": {"src/App.tsx": _FILES["src/App.tsx"]},
    }

    with acting_as(admin_user, project.tenant_id):
        refused = asyncio.run(tool.execute(stale))
        assert "older copy of src/App.tsx" in refused["error"]
        allowed = asyncio.run(tool.execute({**stale, "restore_older_files": True}))
    assert "error" not in allowed, allowed
