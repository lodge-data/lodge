"""A protected item keeps working for everyone while only its editors change it."""

import uuid

import pytest

from backend.tests.api.pipelines.test_app_pipeline_runs import _start
from backend.tests.api.pipelines.test_app_pipeline_runs import intake as intake  # noqa: F401
from backend.tests.api.apps.test_file_upload_finalization import worker as worker  # noqa: F401
from backend.tests.support.asset_sharing_api import authenticate, recipient, restrict
from backend.tests.support.http_fixtures import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _protect(client, db_session, project, kind, asset_id, editor):
    client.headers["Authorization"] = f"Bearer {_token_for(editor)}"
    response = restrict(
        client,
        db_session,
        project,
        kind,
        asset_id,
        [recipient(editor, "editor")],
        general_access="project_view",
    )
    body = response.json()
    assert body["general_access"] == "project_view" and body["edit_restricted"], body
    return body


def test_protected_pipeline_still_runs_for_its_users(
    intake, project, normal_user, admin_user, db_session
):
    client, definition, offers = intake
    _protect(client, db_session, project, "workflow_automation", definition["id"], admin_user)
    authenticate(client, normal_user)
    started = _start(client, project, definition)
    assert started.status_code == 202, started.text
    assert len(offers) == 1


def test_protected_pipeline_refuses_changes_from_pipeline_managers_who_are_not_editors(
    intake, project, normal_user, admin_user, db_session
):
    from backend.modules.permissions import set_role
    from backend.tests.api.access.test_admin_access_by_grant import _grant

    client, definition, _offers = intake
    # Promote the intake runner to a project editor who manages pipelines but
    # is not one of this pipeline's named editors: the lock alone refuses.
    assert set_role(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    _protect(client, db_session, project, "workflow_automation", definition["id"], admin_user)
    _grant(db_session, normal_user, ["tenant.pipeline.manage"])
    db_session.commit()
    authenticate(client, normal_user)
    base = f"/api/admin/pipelines/definitions/{definition['id']}"
    refused = client.patch(base, json={"name": "changed"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"].startswith("Only this pipeline's editors can change it")
    paused = client.post(base + "/pause")
    assert paused.status_code == 403, paused.text
    deleted = client.delete(base)
    assert deleted.status_code == 403, deleted.text
    authenticate(client, admin_user)
    renamed = client.patch(base, json={"name": "Renamed by its editor"})
    assert renamed.status_code == 200, renamed.text
    assert client.post(base + "/pause").status_code == 200


def test_protected_model_refuses_changes_but_stays_visible(
    admin_client, project, normal_user, admin_user, db_session
):
    from backend.modules.permissions import add_member

    created = admin_client.post(
        f"/api/projects/{project.id}/models",
        json={"name": f"Possession model {uuid.uuid4().hex[:6]}", "task_type": "video_events"},
    )
    assert created.status_code == 201, created.text
    model_id = created.json()["id"]
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    db_session.commit()
    _protect(admin_client, db_session, project, "model", model_id, admin_user)

    authenticate(admin_client, normal_user)
    assert admin_client.get(f"/api/models/{model_id}").status_code == 200
    refused = admin_client.patch(f"/api/models/{model_id}", json={"description": "intern edit"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"].startswith("Only this item's editors can change it")

    authenticate(admin_client, admin_user)
    allowed = admin_client.patch(f"/api/models/{model_id}", json={"description": "editor edit"})
    assert allowed.status_code == 200, allowed.text
