"""People find their own shared uploads without exposing other people's files."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from backend.models.project_branches import ProjectBranch
from backend.models.video import VideoAsset
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.members import add_member
from backend.tests.api.misc.test_video_promotion import _seed_video_file
from backend.tests.support.database_roles import owner_role
from backend.tests.support.guest_access import define_dimension
from backend.tests.support.http_fixtures import _token_for

pytestmark = pytest.mark.integration


def test_own_folder_uploads_and_pagination(
    client, admin_client, project, normal_user, admin_user, db_session
):
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    db_session.commit()
    folder_response = admin_client.post(
        f"/api/projects/{project.id}/library/folders", json={"name": "Game videos"}
    )
    assert folder_response.status_code == 201, folder_response.text
    folder_id = folder_response.json()["id"]
    private_response = admin_client.get(f"/api/projects/{project.id}/library/my-files")
    assert private_response.status_code == 200, private_response.text
    private_folder_id = private_response.json()["id"]
    created_at = datetime(2026, 1, 2, tzinfo=timezone.utc)

    def video(video_owner, source_owner, *, video_in_folder=True, file_in_folder=True):
        file = _seed_video_file(db_session, project, source_owner)
        item = VideoAsset(
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=video_owner.id,
            source_file_id=file.id,
            name="game",
            content_type="video/mp4",
            size_bytes=11,
            created_at=created_at,
        )
        db_session.add(item)
        db_session.commit()
        db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        db_session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        items = []
        if file_in_folder:
            items.append({"type": "file", "id": str(file.id)})
        if video_in_folder:
            items.append({"type": "video", "id": str(item.id)})
        if items:
            moved = admin_client.post(
                f"/api/projects/{project.id}/library/move",
                json={"items": items, "destination_id": folder_id},
            )
            assert moved.status_code == 200, moved.text
        return item.id

    mine = {video(normal_user, normal_user) for _ in range(3)}
    other = video(admin_user, admin_user)
    foreign_source = video(normal_user, admin_user)
    foreign_video = video(admin_user, normal_user)
    outside_video = video(normal_user, normal_user, video_in_folder=False)
    outside_source = video(normal_user, normal_user, file_in_folder=False)
    client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"
    path = f"/api/projects/{project.id}/videos"
    first = client.get(path, params={"owned_in_folder": folder_id, "limit": 2})
    assert first.status_code == 200, first.text
    first_ids = [row["id"] for row in first.json()]
    assert len(first_ids) == 2
    second = client.get(
        path, params={"owned_in_folder": folder_id, "limit": 2, "after": first_ids[-1]}
    )
    assert second.status_code == 200, second.text
    second_ids = [row["id"] for row in second.json()]
    assert set(first_ids + second_ids) == {str(identifier) for identifier in mine}
    assert len(second_ids) == 1
    shared_first = client.get(path, params={"in_folder": folder_id, "limit": 2})
    assert shared_first.status_code == 200, shared_first.text
    shared_ids = [row["id"] for row in shared_first.json()]
    cursor = shared_ids[-1]
    while True:
        page = client.get(path, params={"in_folder": folder_id, "limit": 2, "after": cursor})
        assert page.status_code == 200, page.text
        rows = page.json()
        shared_ids.extend(row["id"] for row in rows)
        if len(rows) < 2:
            break
        cursor = rows[-1]["id"]
    assert set(shared_ids) == {
        str(identifier)
        for identifier in (*mine, other, foreign_source, foreign_video, outside_source)
    }
    assert len(shared_ids) == len(set(shared_ids))
    assert str(outside_video) not in shared_ids
    defined = define_dimension(db_session, project, "video_access", ["restricted"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["restricted"]}))})
    )
    hidden_source = db_session.get(VideoAsset, foreign_source).source_file_id
    with owner_role(db_session):
        access_tuple = intern_requirements(db_session, project.id, requirement)
        db_session.execute(
            text("UPDATE videos SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": access_tuple, "id": other},
        )
        db_session.execute(
            text("UPDATE files SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": access_tuple, "id": hidden_source},
        )
    db_session.commit()
    visible = client.get(path, params={"in_folder": folder_id, "limit": 100})
    assert visible.status_code == 200, visible.text
    assert str(other) not in {row["id"] for row in visible.json()}
    assert str(foreign_source) not in {row["id"] for row in visible.json()}
    assert client.get(path, params={"in_folder": folder_id, "after": str(other)}).status_code == 404
    assert client.get(path, params={"in_folder": private_folder_id}).status_code == 404
    assert (
        client.get(path, params={"in_folder": folder_id, "after": str(outside_video)}).status_code
        == 404
    )
    assert (
        client.get(path, params={"in_folder": folder_id, "owned_in_folder": folder_id}).status_code
        == 422
    )
    for inaccessible in (
        other,
        foreign_source,
        foreign_video,
        outside_video,
        outside_source,
        uuid.uuid4(),
    ):
        assert (
            client.get(
                path, params={"owned_in_folder": folder_id, "after": str(inaccessible)}
            ).status_code
            == 404
        )
    assert client.get(path, params={"after": first_ids[-1]}).status_code == 422
    assert client.get(path, params={"owned_in_folder": str(uuid.uuid4())}).status_code == 404
    assert client.get(path, params={"owned_in_folder": private_folder_id}).status_code == 404
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Saved video branch test",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(branch)
    db_session.commit()
    assert (
        admin_client.get(
            path,
            params={"owned_in_folder": folder_id},
            headers={"X-Lodge-Branch-Id": str(branch.id)},
        ).status_code
        == 409
    )
