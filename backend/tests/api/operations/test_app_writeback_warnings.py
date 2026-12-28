"""Exercise write-back advice without sending edits to providers."""

from types import SimpleNamespace

import pytest

from backend.core.auth.base import AuthUser
from backend.models.connectors.accounts import ConnectorAccount
from backend.modules.app_workspaces import private_dependencies
from backend.modules.app_workspaces.writeback import app_review, warnings_of
from backend.tests.api.agent.test_mcp_app_publication_builds import build_worker  # noqa: F401
from backend.tests.api.modeling.test_public_app_serving import _JS, _THEME, _app_workspace
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import sheet_world_fixture  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


def _never(*_args, **_kwargs):
    raise AssertionError("opening an app ran the write-back review")


def test_saved_app_and_publication_recheck_current_configuration(
    publisher,
    world,
    build_worker,  # noqa: F811
    monkeypatch,
):
    sheet_world.mapping(world.session, world.project, world.sheet_table)
    login = ConnectorAccount(
        tenant_id=world.project.tenant_id,
        connector_type="google_drive",
        display_name="Test",
        credentials_encrypted="unread",
        allowed_actions=["read"],
        audience="tenant",
    )
    world.session.add(login)
    world.connector.account_id = login.id
    world.session.add(world.connector)
    world.session.commit()
    workspace = _app_workspace(publisher, world.project)
    assert not workspace["writeback_warnings"]
    base = f"/api/app-workspaces/{workspace['id']}"
    changed = publisher.patch(
        base,
        json={
            "expected_revision": workspace["revision"],
            "files_upsert": {
                "src/edit.ts": "export const edit = (app, action) => app.applyOperation(action);"
            },
        },
    )
    assert changed.status_code == 200, changed.text
    warnings = changed.json()["writeback_warnings"]
    assert any("can read this sheet but not edit it" in w and "Stage" in w for w in warnings)
    review = changed.json()["writeback_review"]
    assert review["scope"] == "project"
    assert [f["status"] for s in review["sources"] for f in s["fields"]] == ["blocked", "blocked"]
    # An app that is only being opened never waits for the review.
    with monkeypatch.context() as opening:
        opening.setattr(private_dependencies, "workspace_review", _never)
        opened = publisher.get(base, params={"with_review": "false"})
    assert opened.status_code == 200, opened.text
    assert opened.json()["source_files"] == publisher.get(base).json()["source_files"]
    assert opened.json()["writeback_review"] is None
    assert publisher.get(base + "/publication").json()["writeback_warnings"] == warnings
    external = publisher.get(f"/api/projects/{world.project.id}/external-apps")
    assert external.json()["writeback_warnings"] == warnings
    builds = base + "/publication/builds"
    build = publisher.post(builds, json={"revision": changed.json()["revision"]})
    assert build.status_code == 202, build.text
    actor, queued = build_worker
    job_id = build.json()["job_id"]
    assert queued == [job_id]
    actor.fn(job_id)
    ready = publisher.get(f"{builds}/{job_id}").json()
    assert ready["status"] == "complete", ready
    assert set(warnings) <= set(ready["warnings"])
    published = publisher.post(
        base + "/publication",
        json={
            "revision": changed.json()["revision"],
            "javascript": _JS,
            "css": "",
            "theme": _THEME,
        },
    )
    assert published.status_code == 200, published.text
    assert published.json()["writeback_warnings"] == warnings
    login.allowed_actions = ["read", "google_drive.Row.update"]
    world.session.add(login)
    world.session.commit()
    assert publisher.get(base + "/publication").json()["writeback_warnings"] == []
    assert not world.sheet.batches
    assert not world.ledger()


def test_scoped_publishers_and_viewers_do_not_receive_mapping_details(world, monkeypatch):
    sheet_world.mapping(world.session, world.project, world.sheet_table)
    user = AuthUser(
        user_id="publisher",
        email="user@example.test",
        display_name="Publisher",
        granted_scopes=["read:entities", "write:apps"],
    )
    monkeypatch.setattr(
        "backend.modules.app_workspaces.writeback.resolve_project_authz",
        lambda *_: SimpleNamespace(can=lambda _: True),
    )
    review = app_review(world.session, world.project.id, user)
    assert review is not None and review.scope == "restricted" and not review.sources
    warnings = warnings_of(review)
    assert len(warnings) == 1 and "administrator" in warnings[0]
    user.granted_scopes = None
    user.public_app_viewer = True
    assert app_review(world.session, world.project.id, user) is None
