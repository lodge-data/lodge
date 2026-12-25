"""HTTP-level tests for the resumable chunked upload routes.

Pins the contract that makes a file larger than the proxy body limit
uploadable at all:

- a file arrives as ordered sub-limit chunks and completes into exactly
  the same File asset a single-request upload would have produced, with
  the bytes and digest of what was actually sent;
- chunks are accepted only in sequence, only within the declared size,
  and only when they match the digest sent with them;
- the two failures a real network produces -- a resent chunk and a
  resent completion -- are no-ops rather than duplicates or errors;
- an incomplete upload cannot be completed, and an abandoned or
  cancelled one leaves nothing staged behind.
"""

from __future__ import annotations

import uuid
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.tokens import issue_token_pair
from backend.core.files.staged_uploads import staged_part_key
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.file_upload_sessions import (
    UPLOAD_SESSION_ABORTED,
    UPLOAD_SESSION_COMPLETED,
    FileUploadSession,
)
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.object_storage import ObjectNotFoundError, get_object_storage
from backend.modules.permissions import add_member

pytestmark = pytest.mark.integration

MOV_MIME = "video/quicktime"


@pytest.fixture(autouse=True)
def active_fixture_tenant(db_session: Session, project: Project) -> None:
    # Exercise real storage admission with a valid tenant identity.
    # The shared project fixture stamps its UUID without inserting a Tenant.
    if db_session.get(Tenant, project.tenant_id) is None:
        db_session.add(
            Tenant(
                id=project.tenant_id,
                name="Chunked upload test tenant",
                slug=f"chunked-upload-{project.tenant_id.hex}",
                status="active",
            )
        )
        db_session.flush()


def _open_session(
    client: TestClient,
    project: Project,
    *,
    size_bytes: int,
    filename: str = "bios.mov",
    content_type: str = MOV_MIME,
):
    return client.post(
        f"/api/projects/{project.id}/files/upload/sessions",
        json={
            "filename": filename,
            "content_type": content_type,
            "size_bytes": size_bytes,
        },
    )


def _send_chunk(
    client: TestClient,
    project: Project,
    session_id: str,
    index: int,
    data: bytes,
    *,
    digest: str | None = None,
):
    return client.put(
        f"/api/projects/{project.id}/files/upload/sessions/{session_id}/chunks/{index}",
        files={"chunk": ("chunk.bin", data, "application/octet-stream")},
        data={"sha256": digest or sha256(data).hexdigest()},
    )


def _complete(client: TestClient, project: Project, session_id: str):
    return client.post(f"/api/projects/{project.id}/files/upload/sessions/{session_id}/complete")


def _upload(
    client: TestClient,
    project: Project,
    payload: bytes,
    *,
    filename: str = "bios.mov",
    content_type: str = MOV_MIME,
):
    """Drive a whole upload the way a client does, returning the file body."""
    opened = _open_session(
        client, project, size_bytes=len(payload), filename=filename, content_type=content_type
    )
    assert opened.status_code == 201, opened.text
    session = opened.json()
    chunk_bytes = session["chunk_bytes"]
    for index, start in enumerate(range(0, len(payload), chunk_bytes)):
        sent = _send_chunk(
            client, project, session["id"], index, payload[start : start + chunk_bytes]
        )
        assert sent.status_code == 200, sent.text
    completed = _complete(client, project, session["id"])
    assert completed.status_code == 200, completed.text
    return session, completed.json()


class TestChunkedUploadHappyPath:
    def test_chunks_join_into_one_file_with_the_bytes_that_were_sent(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A multi-chunk upload is byte-identical to its source.

        The chunk size is shrunk rather than the payload grown: the
        property under test is that parts are joined in order and none is
        dropped, and a handful of tiny parts exercises that as honestly
        as a real video would, without moving megabytes through a test.
        """
        from backend.api.files import chunked_upload

        monkeypatch.setattr(chunked_upload.settings, "upload_chunk_bytes", 8)
        payload = bytes(range(256)) * 3

        session, body = _upload(admin_client, project, payload)

        assert session["chunk_bytes"] == 8
        assert body["filename"] == "bios.mov"
        assert body["content_type"] == MOV_MIME
        assert body["size_bytes"] == len(payload)
        assert body["has_blob"] is True
        assert body["content_hash"] == sha256(payload).hexdigest()

        db_session.expire_all()
        file_asset = db_session.get(FileAsset, uuid.UUID(body["id"]))
        assert file_asset is not None
        assert file_asset.created_by == admin_user.id
        assert file_asset.extra_metadata == {"source": "project_file_upload"}
        assert get_object_storage().get(file_asset.blob_key) == payload

    def test_a_single_chunk_upload_is_an_ordinary_file(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        payload = b"one chunk is enough"

        _session, body = _upload(admin_client, project, payload)

        assert body["size_bytes"] == len(payload)
        assert body["content_hash"] == sha256(payload).hexdigest()

    def test_completion_releases_every_staged_part(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.api.files import chunked_upload

        monkeypatch.setattr(chunked_upload.settings, "upload_chunk_bytes", 4)
        payload = b"sixteen bytes!!!"

        session, _body = _upload(admin_client, project, payload)

        storage = get_object_storage()
        for index in range(4):
            key = staged_part_key(
                project_id=project.id,
                session_id=uuid.UUID(session["id"]),
                index=index,
            )
            assert not storage.exists(key)

    def test_progress_can_be_read_back_to_resume_from(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.api.files import chunked_upload

        monkeypatch.setattr(chunked_upload.settings, "upload_chunk_bytes", 4)
        opened = _open_session(admin_client, project, size_bytes=12)
        session_id = opened.json()["id"]
        _send_chunk(admin_client, project, session_id, 0, b"abcd")

        progress = admin_client.get(
            f"/api/projects/{project.id}/files/upload/sessions/{session_id}"
        )

        assert progress.status_code == 200, progress.text
        assert progress.json()["received_bytes"] == 4
        assert progress.json()["next_chunk_index"] == 1
        assert progress.json()["status"] == "open"


class TestChunkedUploadRetries:
    def test_resending_a_stored_chunk_is_a_no_op(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The client cannot tell whether an interrupted request landed.

        Sending it again therefore has to be safe: counting those bytes
        twice would push ``received_bytes`` past the declared size and
        strand an upload that did nothing wrong.
        """
        from backend.api.files import chunked_upload

        monkeypatch.setattr(chunked_upload.settings, "upload_chunk_bytes", 4)
        opened = _open_session(admin_client, project, size_bytes=8)
        session_id = opened.json()["id"]
        _send_chunk(admin_client, project, session_id, 0, b"abcd")

        again = _send_chunk(admin_client, project, session_id, 0, b"abcd")

        assert again.status_code == 200, again.text
        assert again.json()["received_bytes"] == 4
        assert again.json()["next_chunk_index"] == 1

    def test_completing_twice_returns_the_same_file(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        session, body = _upload(admin_client, project, b"completed once")

        again = _complete(admin_client, project, session["id"])

        assert again.status_code == 200, again.text
        assert again.json()["id"] == body["id"]
        db_session.expire_all()
        files = db_session.query(FileAsset).filter(FileAsset.filename == "bios.mov").all()
        assert len(files) == 1

    def test_a_chunk_out_of_order_names_the_one_expected(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.api.files import chunked_upload

        monkeypatch.setattr(chunked_upload.settings, "upload_chunk_bytes", 4)
        opened = _open_session(admin_client, project, size_bytes=12)
        session_id = opened.json()["id"]

        skipped = _send_chunk(admin_client, project, session_id, 2, b"efgh")

        assert skipped.status_code == 409
        assert skipped.json()["detail"] == "Expected chunk 0"


class TestChunkedUploadRejections:
    def test_a_corrupted_chunk_is_refused(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        opened = _open_session(admin_client, project, size_bytes=4)
        session_id = opened.json()["id"]

        corrupted = _send_chunk(
            admin_client,
            project,
            session_id,
            0,
            b"abcd",
            digest=sha256(b"efgh").hexdigest(),
        )

        assert corrupted.status_code == 400
        assert corrupted.json()["detail"] == "Chunk failed its SHA-256 check"

    def test_chunks_cannot_exceed_the_declared_size(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        opened = _open_session(admin_client, project, size_bytes=4)
        session_id = opened.json()["id"]

        overflowing = _send_chunk(admin_client, project, session_id, 0, b"far too many bytes")

        assert overflowing.status_code == 400
        assert overflowing.json()["detail"] == "Chunks exceed the declared file size"

    def test_a_chunk_larger_than_the_plan_is_refused(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.api.files import chunked_upload

        monkeypatch.setattr(chunked_upload.settings, "upload_chunk_bytes", 4)
        opened = _open_session(admin_client, project, size_bytes=64)
        session_id = opened.json()["id"]

        oversized = _send_chunk(admin_client, project, session_id, 0, b"nine byte")

        assert oversized.status_code == 413

    def test_an_incomplete_upload_cannot_be_completed(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.api.files import chunked_upload

        monkeypatch.setattr(chunked_upload.settings, "upload_chunk_bytes", 4)
        opened = _open_session(admin_client, project, size_bytes=8)
        session_id = opened.json()["id"]
        _send_chunk(admin_client, project, session_id, 0, b"abcd")

        premature = _complete(admin_client, project, session_id)

        assert premature.status_code == 409
        assert "4 of 8 bytes" in premature.json()["detail"]

    def test_a_file_over_the_ceiling_is_refused_before_any_bytes_move(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.api.files import chunked_upload

        monkeypatch.setattr(chunked_upload.settings, "max_chunked_upload_bytes", 1024)

        refused = _open_session(admin_client, project, size_bytes=4096)

        assert refused.status_code == 413
        # The ceiling has to be readable at whatever scale it is set to.
        # Phrased in fixed megabytes this sentence would have told the
        # operator their file exceeded a limit of "0 MB".
        assert refused.json()["detail"] == "File too large (max 1 KB)"

    def test_a_file_the_scanner_cannot_accept_is_refused_before_any_bytes_move(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.api.files import chunked_upload
        from backend.core.security import malware

        monkeypatch.setattr(chunked_upload.settings, "max_chunked_upload_bytes", 4 * 1024**3)
        monkeypatch.setattr(malware, "MAX_SCAN_BYTES", 2048)
        monkeypatch.setattr(chunked_upload.settings, "malware_scan_required", True)

        refused = _open_session(admin_client, project, size_bytes=4096)

        assert refused.status_code == 413
        assert refused.json()["detail"] == "File too large (max 2 KB)"

    def test_the_scanner_ceiling_does_not_apply_when_scanning_is_off(
        self,
        admin_client: TestClient,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.api.files import chunked_upload
        from backend.core.security import malware

        monkeypatch.setattr(malware, "MAX_SCAN_BYTES", 2048)
        monkeypatch.setattr(chunked_upload.settings, "malware_scan_required", False)

        opened = _open_session(admin_client, project, size_bytes=4096)

        assert opened.status_code == 201

    def test_an_over_long_filename_is_refused_not_a_server_error(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        """The column bound belongs on the request, not on PostgreSQL.

        Without it the name reaches the database and the caller gets a
        500 for an input the API could have refused.
        """
        refused = _open_session(admin_client, project, size_bytes=16, filename="a" * 600 + ".mov")

        assert refused.status_code == 422

    def test_an_empty_file_is_refused(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        refused = _open_session(admin_client, project, size_bytes=0)

        assert refused.status_code == 400

    def test_an_unknown_session_is_not_found(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        missing = _complete(admin_client, project, str(uuid.uuid4()))

        assert missing.status_code == 404

    def test_a_non_member_cannot_open_an_upload(
        self,
        user_client: TestClient,
        project: Project,
    ) -> None:
        refused = _open_session(user_client, project, size_bytes=16)

        assert refused.status_code in (403, 404)


def _act_as(client: TestClient, user: User) -> TestClient:
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(user).access_token}"})
    return client


class TestChunkedUploadOwnership:
    """A session answers only to the person who opened it."""

    @pytest.fixture
    def foreign_session_id(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> str:
        opened = _open_session(admin_client, project, size_bytes=8)
        assert opened.status_code == 201
        add_member(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
        _act_as(admin_client, normal_user)
        return opened.json()["id"]

    def test_another_writer_cannot_read_append_complete_or_abort_it(
        self,
        admin_client: TestClient,
        project: Project,
        foreign_session_id: str,
    ) -> None:
        base = f"/api/projects/{project.id}/files/upload/sessions/{foreign_session_id}"

        responses = {
            "read": admin_client.get(base),
            "append": _send_chunk(admin_client, project, foreign_session_id, 0, b"intruder"),
            "complete": _complete(admin_client, project, foreign_session_id),
            "abort": admin_client.delete(base),
        }

        assert {name: r.status_code for name, r in responses.items()} == {
            "read": 404,
            "append": 404,
            "complete": 404,
            "abort": 404,
        }

    def test_the_other_writer_can_still_run_their_own_upload(
        self,
        admin_client: TestClient,
        project: Project,
        foreign_session_id: str,
    ) -> None:
        _, body = _upload(admin_client, project, b"own bytes")

        assert body["size_bytes"] == len(b"own bytes")


class TestChunkedUploadAbort:
    def test_aborting_drops_the_staged_parts_and_closes_the_session(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.api.files import chunked_upload

        monkeypatch.setattr(chunked_upload.settings, "upload_chunk_bytes", 4)
        opened = _open_session(admin_client, project, size_bytes=8)
        session_id = opened.json()["id"]
        _send_chunk(admin_client, project, session_id, 0, b"abcd")

        cancelled = admin_client.delete(
            f"/api/projects/{project.id}/files/upload/sessions/{session_id}"
        )

        assert cancelled.status_code == 204, cancelled.text
        key = staged_part_key(project_id=project.id, session_id=uuid.UUID(session_id), index=0)
        storage = get_object_storage()
        assert not storage.exists(key)
        with pytest.raises(ObjectNotFoundError):
            storage.get(key)
        db_session.expire_all()
        upload = db_session.get(FileUploadSession, uuid.UUID(session_id))
        assert upload is not None
        assert upload.status == UPLOAD_SESSION_ABORTED

    def test_a_cancelled_upload_refuses_further_chunks(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        opened = _open_session(admin_client, project, size_bytes=8)
        session_id = opened.json()["id"]
        admin_client.delete(f"/api/projects/{project.id}/files/upload/sessions/{session_id}")

        late = _send_chunk(admin_client, project, session_id, 0, b"abcd")

        assert late.status_code == 409
        assert late.json()["detail"] == "Upload was cancelled"

    def test_a_completed_upload_cannot_be_aborted(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        session, _body = _upload(admin_client, project, b"already done")

        refused = admin_client.delete(
            f"/api/projects/{project.id}/files/upload/sessions/{session['id']}"
        )

        assert refused.status_code == 409
        db_session.expire_all()
        upload = db_session.get(FileUploadSession, uuid.UUID(session["id"]))
        assert upload is not None
        assert upload.status == UPLOAD_SESSION_COMPLETED
