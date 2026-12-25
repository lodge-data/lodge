"""Storyboard routes: lazy generation, ready manifests, sheets, and their access gates."""

from __future__ import annotations

import io
import uuid
from contextlib import contextmanager
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import update
from sqlmodel import Session, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.models.video_storyboards import VideoStoryboard
from backend.modules.object_storage import ObjectNotFoundError, get_object_storage
from backend.modules.object_storage.tenant_scoped import project_storage_scope
from backend.modules.video_storyboards.store import MAX_ATTEMPTS
from backend.tests.conftest import _token_for
from backend.tests.unit.misc.test_video_storyboard_generation import _clip
from backend.workers import video_storyboards

pytestmark = pytest.mark.integration


@pytest.fixture
def offers(monkeypatch: pytest.MonkeyPatch, db_session: Session) -> list[tuple[str, str]]:
    """Queued generations, with the worker sharing the test transaction."""

    @contextmanager
    def worker_session():
        try:
            with Session(
                bind=db_session.get_bind(), join_transaction_mode="create_savepoint"
            ) as session:
                yield session
        finally:
            db_session.expire_all()

    monkeypatch.setattr(video_storyboards.runtime, "get_session", worker_session)
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        video_storyboards.generate_video_storyboard, "send", lambda *args: sent.append(args)
    )
    return sent


def _upload(client: TestClient, project: Project, name: str, data: bytes, content_type: str) -> str:
    response = client.post(
        f"/api/projects/{project.id}/files/upload",
        files={"file": (name, data, content_type)},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _storyboard(client: TestClient, project: Project, file_id: str):
    return client.get(f"/api/projects/{project.id}/files/{file_id}/storyboard")


def _sheet(client: TestClient, project: Project, file_id: str, sheet: int):
    return client.get(f"/api/projects/{project.id}/files/{file_id}/storyboard/{sheet}")


def _work(project: Project, offer: tuple[str, str]) -> None:
    with tenant_scope(project.tenant_id):
        video_storyboards.generate_video_storyboard.fn(*offer)


def _rows(db_session: Session, file_id: str) -> list[VideoStoryboard]:
    db_session.expire_all()
    return list(
        db_session.exec(
            select(VideoStoryboard).where(VideoStoryboard.file_id == uuid.UUID(file_id))
        ).all()
    )


def _age(db_session: Session, file_id: str, hours: int) -> None:
    db_session.execute(
        update(VideoStoryboard)
        .where(VideoStoryboard.file_id == uuid.UUID(file_id))
        .values(updated_at=utcnow() - timedelta(hours=hours))
    )
    db_session.commit()


def test_first_request_queues_once_and_the_ready_storyboard_serves_sheets(
    admin_client: TestClient, project: Project, offers: list, db_session: Session
) -> None:
    file_id = _upload(admin_client, project, "game.mov", _clip(6, gop=30), "video/quicktime")

    first = _storyboard(admin_client, project, file_id)
    second = _storyboard(admin_client, project, file_id)

    assert first.status_code == 200 and first.json() == {"status": "pending"}
    assert first.headers["cache-control"] == "private, no-store"
    assert second.json() == {"status": "pending"}
    assert len(offers) == 1
    assert _sheet(admin_client, project, file_id, 0).status_code == 404

    _work(project, offers[0])
    ready = _storyboard(admin_client, project, file_id)

    assert ready.status_code == 200
    assert ready.headers["cache-control"] == "private, no-cache"
    assert ready.json() == {
        "status": "ready",
        "version": 1,
        "tile_width": 240,
        "tile_height": 136,
        "columns": 10,
        "rows": 10,
        "times": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
        "sheet_count": 1,
        "overview": [0, 1, 2, 3, 4, 5],
    }
    assert len(offers) == 1
    for sheet in (0, 1):
        response = _sheet(admin_client, project, file_id, sheet)
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["cache-control"] == "private, no-cache"
        assert Image.open(io.BytesIO(response.content)).size == (2400, 136)
        revalidated = admin_client.get(
            f"/api/projects/{project.id}/files/{file_id}/storyboard/{sheet}",
            headers={"If-None-Match": response.headers["etag"]},
        )
        assert revalidated.status_code == 304 and revalidated.content == b""
    unchanged = admin_client.get(
        f"/api/projects/{project.id}/files/{file_id}/storyboard",
        headers={"If-None-Match": ready.headers["etag"]},
    )
    assert unchanged.status_code == 304
    assert _sheet(admin_client, project, file_id, 2).status_code == 404
    assert _sheet(admin_client, project, file_id, -1).status_code == 404


def test_storyboards_are_gated_like_the_file(
    admin_client: TestClient, project: Project, normal_user: User, offers: list
) -> None:
    file_id = _upload(admin_client, project, "game.mov", _clip(2, gop=30), "video/quicktime")
    other = admin_client.post("/api/projects", json={"name": "Elsewhere"})
    assert other.status_code in (200, 201), other.text
    elsewhere = other.json()["id"]

    cross_project = admin_client.get(f"/api/projects/{elsewhere}/files/{file_id}/storyboard")
    cross_sheet = admin_client.get(f"/api/projects/{elsewhere}/files/{file_id}/storyboard/0")
    admin_client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"
    outsider = _storyboard(admin_client, project, file_id)

    assert cross_project.status_code == 404
    assert cross_sheet.status_code == 404
    assert outsider.status_code == 404
    assert offers == []


def test_audio_and_non_media_files_are_unavailable(
    admin_client: TestClient, project: Project, offers: list, db_session: Session
) -> None:
    audio = _upload(admin_client, project, "call.mp3", b"ID3" + bytes(64), "audio/mpeg")
    page = _upload(admin_client, project, "page.html", b"<p>hi</p>", "text/html")

    for file_id in (audio, page):
        response = _storyboard(admin_client, project, file_id)
        assert response.json() == {"status": "unavailable"}
        assert response.headers["cache-control"] == "private, no-store"
        assert _rows(db_session, file_id) == []
    assert offers == []


def test_an_undecodable_video_fails_permanently(
    admin_client: TestClient, project: Project, offers: list, db_session: Session
) -> None:
    file_id = _upload(admin_client, project, "broken.mp4", b"not a video" * 50, "video/mp4")
    _storyboard(admin_client, project, file_id)

    _work(project, offers[0])
    _age(db_session, file_id, hours=2)
    response = _storyboard(admin_client, project, file_id)

    assert response.json() == {"status": "unavailable"}
    assert len(offers) == 1
    [row] = _rows(db_session, file_id)
    assert (row.status, row.attempts, row.blob_key) == ("failed", MAX_ATTEMPTS, None)


def test_a_transient_failure_is_retried_after_it_waits(
    admin_client: TestClient,
    project: Project,
    offers: list,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    file_id = _upload(admin_client, project, "game.mov", _clip(2, gop=30), "video/quicktime")
    _storyboard(admin_client, project, file_id)

    def storage_down(*_args, **_kwargs):
        raise ConnectionError("storage went away")

    monkeypatch.setattr(video_storyboards, "generate_storyboard", storage_down)
    with pytest.raises(ConnectionError):
        _work(project, offers[0])

    assert _storyboard(admin_client, project, file_id).json() == {"status": "unavailable"}
    assert len(offers) == 1
    _age(db_session, file_id, hours=2)
    assert _storyboard(admin_client, project, file_id).json() == {"status": "pending"}
    assert len(offers) == 2
    [row] = _rows(db_session, file_id)
    assert (row.status, row.attempts) == ("pending", 1)


def test_an_abandoned_generation_is_requeued_and_the_stale_worker_does_nothing(
    admin_client: TestClient, project: Project, offers: list, db_session: Session
) -> None:
    file_id = _upload(admin_client, project, "game.mov", _clip(2, gop=30), "video/quicktime")
    _storyboard(admin_client, project, file_id)
    _age(db_session, file_id, hours=2)

    assert _storyboard(admin_client, project, file_id).json() == {"status": "pending"}
    assert len(offers) == 2 and offers[0][0] == offers[1][0] and offers[0][1] != offers[1][1]

    _work(project, offers[0])
    [row] = _rows(db_session, file_id)
    assert row.status == "pending"
    _work(project, offers[1])
    assert _storyboard(admin_client, project, file_id).json()["status"] == "ready"


def test_a_new_source_blob_regenerates_and_removes_the_old_storyboard(
    admin_client: TestClient, project: Project, offers: list, db_session: Session
) -> None:
    file_id = _upload(admin_client, project, "game.mov", _clip(2, gop=30), "video/quicktime")
    _storyboard(admin_client, project, file_id)
    _work(project, offers[0])
    old_manifest_etag = _storyboard(admin_client, project, file_id).headers["etag"]
    old_sheet_etag = _sheet(admin_client, project, file_id, 0).headers["etag"]
    [old] = _rows(db_session, file_id)
    assert old.status == "ready" and old.blob_key is not None
    old_blob = old.blob_key
    replacement = _upload(admin_client, project, "longer.mov", _clip(4, gop=30), "video/quicktime")
    new_source = db_session.get(FileAsset, uuid.UUID(replacement)).blob_key
    db_session.execute(
        update(FileAsset).where(FileAsset.id == uuid.UUID(file_id)).values(blob_key=new_source)
    )
    db_session.commit()

    stale = _storyboard(admin_client, project, file_id)
    assert stale.json() == {"status": "pending"}
    assert len(offers) == 2
    _work(project, offers[1])

    # Revalidating with the old validators returns the new storyboard, never a 304.
    refreshed = admin_client.get(
        f"/api/projects/{project.id}/files/{file_id}/storyboard",
        headers={"If-None-Match": old_manifest_etag},
    )
    assert refreshed.status_code == 200
    ready = refreshed.json()
    assert ready["times"] == [0.0, 1.0, 2.0, 3.0]
    sheet = admin_client.get(
        f"/api/projects/{project.id}/files/{file_id}/storyboard/0",
        headers={"If-None-Match": old_sheet_etag},
    )
    assert sheet.status_code == 200 and sheet.headers["etag"] != old_sheet_etag
    [current] = _rows(db_session, file_id)
    assert current.source_key == new_source and current.blob_key != old_blob
    with project_storage_scope(project.tenant_id, project.id):
        with pytest.raises(ObjectNotFoundError):
            get_object_storage().get(old_blob)
        assert get_object_storage().get(current.blob_key)


def test_purging_a_branch_removes_its_files_storyboards(
    admin_client: TestClient, project: Project, offers: list, db_session: Session
) -> None:
    from backend.modules.project_branches.purge import purge_branch_state
    from backend.tests.integration.branches.branch_merge_helpers import new_branch

    on_main = _upload(admin_client, project, "main.mov", _clip(2, gop=30), "video/quicktime")
    _storyboard(admin_client, project, on_main)
    branch = new_branch(db_session, project)
    admin_client.headers["X-Lodge-Branch-Id"] = str(branch.id)
    try:
        on_branch = _upload(
            admin_client, project, "branch.mov", _clip(2, gop=30), "video/quicktime"
        )
        assert _storyboard(admin_client, project, on_branch).json() == {"status": "pending"}
        for offer in offers:
            _work(project, offer)
        assert _storyboard(admin_client, project, on_branch).json()["status"] == "ready"
    finally:
        del admin_client.headers["X-Lodge-Branch-Id"]
    [main_board] = _rows(db_session, on_main)
    [branch_board] = _rows(db_session, on_branch)
    main_blob, branch_blob = main_board.blob_key, branch_board.blob_key
    assert main_blob and branch_blob and branch_board.project_branch_id is None

    with project_storage_scope(project.tenant_id, project.id):
        purge_branch_state(db_session, branch_id=branch.id)
        db_session.commit()
        with pytest.raises(ObjectNotFoundError):
            get_object_storage().get(branch_blob)
        assert get_object_storage().get(main_blob)
    assert _rows(db_session, on_branch) == []
