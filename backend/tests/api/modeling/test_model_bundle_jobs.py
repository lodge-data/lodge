"""Bundle registration runs as a job the requester polls, off the request path."""

from __future__ import annotations

import hashlib
import json
import resource
import shutil
import sys
import tempfile
import uuid
import zipfile
from collections import namedtuple
from collections.abc import Callable
from types import SimpleNamespace
from typing import IO, Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.file_asset import FileAsset
from backend.models.modeling.lifecycle import ModelVersion
from backend.models.projects.projects import Project
from backend.modules.modeling import artifact_versions, bundle_staging
from backend.modules.modeling.bundle_staging import STAGE_PASSES, BundleSource
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.object_storage.base import StoredObject
from backend.tests.conftest import _token_for
from backend.tests.support.database_roles import owner_role
from backend.tests.support.http_fixtures import _create_user
from backend.tests.support.model_bundle_jobs import offer_bundle_job, run_queued_bundle_jobs
from backend.tests.support.model_runner_fixtures import (
    CARD,
    MANIFEST,
    bundle_bytes,
    create_video_model,
    upload_file,
)
from backend.workers import model_bundle_jobs

pytestmark = pytest.mark.integration

GIB = 1024**3
_Usage = namedtuple("_Usage", "total used free")


def _start(client: TestClient, model_id: str, file_id: str):
    return client.post(f"/api/models/{model_id}/versions/from-file", json={"file_id": file_id})


def _poll(client: TestClient, location: str) -> dict[str, Any]:
    response = client.get(location)
    assert response.status_code == 200, response.text
    return response.json()


def _model_versions(db_session: Session, model_id: str) -> list[ModelVersion]:
    db_session.expire_all()
    return list(
        db_session.exec(
            select(ModelVersion).where(ModelVersion.model_id == uuid.UUID(model_id))
        ).all()
    )


def test_registration_answers_202_with_a_job_that_ends_in_the_version(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    model = create_video_model(admin_client, project)
    data = bundle_bytes()
    file_id = upload_file(admin_client, project, "possessions.tar.gz", data, "application/gzip")

    response = _start(admin_client, model["id"], file_id)

    assert response.status_code == 202, response.text
    queued = response.json()
    assert response.headers["location"] == f"/api/models/{model['id']}/bundle-jobs/{queued['id']}"
    assert queued["operation"] == "register_file"
    assert queued["status"] == "queued"
    assert queued["model_version"] is None and queued["error"] is None
    assert _model_versions(db_session, model["id"]) == []

    run_queued_bundle_jobs()
    done = _poll(admin_client, response.headers["location"])

    assert done["status"] == "succeeded"
    assert done["phase"] == "Complete"
    assert done["completed_at"] is not None
    assert done["bytes_total"] == STAGE_PASSES * len(data)
    assert done["bytes_done"] == done["bytes_total"]
    (version,) = _model_versions(db_session, model["id"])
    assert done["model_version"]["id"] == str(version.id)
    assert version.artifact_sha256 == hashlib.sha256(data).hexdigest()
    assert version.training_summary["bundle"]["bundle_job_id"] == done["id"]


def test_a_failed_job_reports_the_refusal_and_the_status_the_request_used_to_answer(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "broken.zip", b"not a zip", "application/zip")

    response = _start(admin_client, model["id"], file_id)
    run_queued_bundle_jobs()
    failed = _poll(admin_client, response.headers["location"])

    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "bundle_invalid"
    assert failed["error"]["status"] == 422
    assert failed["model_version"] is None
    assert _model_versions(db_session, model["id"]) == []


def test_cancelling_a_queued_job_ends_it_before_a_worker_takes_it(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")
    location = _start(admin_client, model["id"], file_id).headers["location"]

    cancelled = admin_client.post(f"{location}/cancel")
    run_queued_bundle_jobs()

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["cancel_requested"] is True
    assert _poll(admin_client, location)["status"] == "cancelled"
    assert admin_client.post(f"{location}/cancel").json()["status"] == "cancelled"
    assert _model_versions(db_session, model["id"]) == []


def test_only_the_requester_can_read_or_cancel_a_job(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")
    location = _start(admin_client, model["id"], file_id).headers["location"]
    other = _create_user(db_session, email="other-admin@test.local", is_admin=True)
    admin_client.headers["Authorization"] = f"Bearer {_token_for(other)}"

    read = admin_client.get(location)
    cancel = admin_client.post(f"{location}/cancel")
    unknown = admin_client.get(f"/api/models/{model['id']}/bundle-jobs/{uuid.uuid4()}")

    assert read.status_code == 404
    assert read.json()["detail"]["code"] == "bundle_job_not_found"
    assert cancel.status_code == 404
    assert unknown.status_code == 404


def test_a_retried_job_finds_the_version_its_lost_attempt_recorded(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")
    location = _start(admin_client, model["id"], file_id).headers["location"]
    run_queued_bundle_jobs()
    first = _poll(admin_client, location)
    # The worker recorded the version and died before marking the job done.
    with owner_role(db_session):
        db_session.execute(
            text(
                "UPDATE model_bundle_jobs SET status='queued', phase='Waiting for a worker', "
                "result=NULL, completed_at=NULL, lease_token=NULL, lease_expires_at=NULL "
                "WHERE id=:id"
            ),
            {"id": first["id"]},
        )
        db_session.commit()

    offer_bundle_job(uuid.UUID(first["id"]))
    run_queued_bundle_jobs()
    retried = _poll(admin_client, location)

    assert retried["status"] == "succeeded"
    assert retried["model_version"]["id"] == first["model_version"]["id"]
    assert len(_model_versions(db_session, model["id"])) == 1


def test_a_job_waits_for_worker_disk_and_then_finishes(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")
    location = _start(admin_client, model["id"], file_id).headers["location"]
    real_disk_usage = shutil.disk_usage
    monkeypatch.setattr(
        model_bundle_jobs.shutil, "disk_usage", lambda _path: _Usage(100 * GIB, 100 * GIB, 0)
    )

    run_queued_bundle_jobs()
    waiting = _poll(admin_client, location)
    monkeypatch.setattr(model_bundle_jobs.shutil, "disk_usage", real_disk_usage)
    offer_bundle_job(uuid.UUID(waiting["id"]))
    run_queued_bundle_jobs()

    assert waiting["status"] == "queued"
    assert waiting["phase"] == "Waiting for worker disk space"
    assert _poll(admin_client, location)["status"] == "succeeded"


def test_a_bundle_larger_than_the_worker_disk_fails_with_507(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")
    location = _start(admin_client, model["id"], file_id).headers["location"]
    monkeypatch.setattr(model_bundle_jobs.shutil, "disk_usage", lambda _path: _Usage(1024, 0, 1024))

    run_queued_bundle_jobs()
    failed = _poll(admin_client, location)

    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "bundle_exceeds_worker_disk"
    assert failed["error"]["status"] == 507


def test_registering_inside_a_worker_transaction_widens_its_idle_limit(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, str] = {}

    def stage(model: Any, source: BundleSource) -> Any:
        seen["timeout"] = db_session.execute(
            text("SHOW idle_in_transaction_session_timeout")
        ).scalar_one()
        return SimpleNamespace(created_keys=())

    monkeypatch.setattr(artifact_versions, "stage_bundle", stage)
    monkeypatch.setattr(artifact_versions, "own_staged_objects", lambda session, staged: None)
    monkeypatch.setattr(artifact_versions, "record_bundle_version", lambda session, **kw: kw)
    db_session.execute(text("SELECT 1"))

    artifact_versions.register_bundle_version(
        db_session,
        model=SimpleNamespace(),  # type: ignore[arg-type]
        source=BundleSource(filename="b.zip", size_bytes=1, origin={}, write_to=lambda t: None),
        actor_id=uuid.uuid4(),
    )

    assert seen["timeout"] == "2h"


# --- A bundle over a gibibyte, end to end -----------------------------------------------

LARGE_MEMBER_BYTES = GIB + 1024 * 1024
_CHUNK = bytes(range(256)) * 4096  # 1 MiB of distinguishable bytes


class _HashingSink:
    """A write-only stream that hashes and counts, forwarding to ``target`` when given."""

    def __init__(self, target: IO[bytes] | None = None) -> None:
        self.target = target
        self.digest = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> int:
        self.digest.update(data)
        self.size += len(data)
        if self.target is not None:
            self.target.write(data)
        return len(data)

    def flush(self) -> None:
        return None


def _write_large_bundle(target: Any) -> None:
    """A stored (uncompressed) zip: manifest, card and a weights file over 1 GiB.

    Entries carry a fixed timestamp, so every generation is byte-identical.
    """

    def entry(name: str) -> zipfile.ZipInfo:
        return zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))

    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr(entry("lodge-model.json"), json.dumps(MANIFEST))
        archive.writestr(entry("MODEL_CARD.md"), CARD)
        with archive.open(entry("weights.bin"), "w", force_zip64=True) as weights:
            for _ in range(LARGE_MEMBER_BYTES // len(_CHUNK)):
                weights.write(_CHUNK)


class _GeneratedBlobStorage:
    """Object storage in front of the real one, for one generated source and its artifact.

    Object storage is the external system here. The source blob is generated as it is read,
    and the stored artifact is hashed as it is written instead of kept, so the test holds
    neither copy on disk. Everything else goes to the real storage.
    """

    def __init__(self, inner: Any, source_key: str, stored: dict[str, tuple[int, str]]) -> None:
        self.inner, self.source_key, self.stored = inner, source_key, stored

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        if key != self.source_key:
            return self.inner.download_to(key, destination)
        sink = _HashingSink(destination)
        _write_large_bundle(sink)
        return sink.size

    def put(self, key: str, data: Any, *, content_type: str | None = None) -> StoredObject:
        if "/artifacts/" not in key:
            return self.inner.put(key, data, content_type=content_type)
        sink = _HashingSink()
        while chunk := data.read(8 * 1024 * 1024):
            sink.write(chunk)
        self.stored[key] = (sink.size, sink.digest.hexdigest())
        return StoredObject(key=key, size=sink.size, content_type=content_type)

    def exists(self, key: str) -> bool:
        return key in self.stored or self.inner.exists(key)

    def range_reader(self, key: str) -> Any:
        if key in self.stored:
            return SimpleNamespace(size=self.stored[key][0])
        return self.inner.range_reader(key)

    def delete(self, key: str) -> None:
        if self.stored.pop(key, None) is None:
            self.inner.delete(key)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def _peak_rss_bytes() -> int:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def _route_storage(
    monkeypatch: pytest.MonkeyPatch, source_key: str, stored: dict[str, tuple[int, str]]
) -> None:
    real: Callable[[], Any] = get_object_storage

    def storage() -> _GeneratedBlobStorage:
        return _GeneratedBlobStorage(real(), source_key, stored)

    for module in (model_bundle_jobs, bundle_staging, artifact_versions):
        monkeypatch.setattr(module, "get_object_storage", storage)


def test_a_bundle_over_a_gibibyte_registers_end_to_end(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    free = shutil.disk_usage(tempfile.gettempdir()).free
    spool_needs = LARGE_MEMBER_BYTES + model_bundle_jobs.DISK_HEADROOM_BYTES + GIB
    if free < spool_needs:
        pytest.skip(
            f"The worker spools the bundle to temporary disk: {spool_needs} bytes needed, "
            f"{free} free"
        )
    counter = _HashingSink()
    _write_large_bundle(counter)
    size, sha256 = counter.size, counter.digest.hexdigest()
    assert size > GIB
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "weights.zip", b"placeholder", "application/zip")
    with owner_role(db_session):
        file_asset = db_session.get(FileAsset, uuid.UUID(file_id))
        assert file_asset is not None
        file_asset.size_bytes = size
        db_session.add(file_asset)
        db_session.commit()
        source_key = file_asset.blob_key
    stored: dict[str, tuple[int, str]] = {}
    _route_storage(monkeypatch, source_key, stored)
    rss_before = _peak_rss_bytes()

    response = _start(admin_client, model["id"], file_id)
    run_queued_bundle_jobs()
    done = _poll(admin_client, response.headers["location"])

    assert response.status_code == 202, response.text
    assert done["status"] == "succeeded", done
    assert done["bytes_total"] == STAGE_PASSES * size
    (version,) = _model_versions(db_session, model["id"])
    assert version.artifact_size_bytes == size
    assert version.artifact_sha256 == sha256
    assert stored[version.artifact_key] == (size, sha256)
    assert version.training_summary["bundle"]["extracted_bytes"] > GIB
    with project_storage_scope(project.tenant_id, project.id):
        assert get_object_storage().exists(version.manifest_key)
    # Streamed, not buffered: the process never held the bundle in memory.
    assert _peak_rss_bytes() - rss_before < 256 * 1024 * 1024


@pytest.mark.parametrize("interruption", ["shutdown", "time_limit"])
def test_an_interrupted_actor_hands_its_job_back_to_recovery(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    interruption: str,
) -> None:
    from dramatiq.middleware import Shutdown, TimeLimitExceeded

    reason = Shutdown if interruption == "shutdown" else TimeLimitExceeded
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")
    location = _start(admin_client, model["id"], file_id).headers["location"]
    stage = model_bundle_jobs.stage_bundle

    def interrupted(*args: Any, **kwargs: Any) -> Any:
        raise reason()

    monkeypatch.setattr(model_bundle_jobs, "stage_bundle", interrupted)
    with pytest.raises(reason):
        run_queued_bundle_jobs()
    handed_back = _poll(admin_client, location)
    monkeypatch.setattr(model_bundle_jobs, "stage_bundle", stage)
    offer_bundle_job(uuid.UUID(handed_back["id"]))
    run_queued_bundle_jobs()

    assert handed_back["status"] in {"queued", "running"}
    assert handed_back["completed_at"] is None
    assert _poll(admin_client, location)["status"] == "succeeded"
    assert len(_model_versions(db_session, model["id"])) == 1


def test_a_job_past_its_deadline_fails_as_a_timeout_and_records_nothing(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.core.runtime import RunDeadlineExceeded

    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")
    location = _start(admin_client, model["id"], file_id).headers["location"]

    def past_deadline(*args: Any, **kwargs: Any) -> Any:
        raise RunDeadlineExceeded("model bundle job passed its deadline")

    monkeypatch.setattr(model_bundle_jobs, "stage_bundle", past_deadline)
    run_queued_bundle_jobs()
    failed = _poll(admin_client, location)

    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "bundle_job_deadline_exceeded"
    assert failed["error"]["status"] == 504
    assert _model_versions(db_session, model["id"]) == []


def _change_file(db_session: Session, file_id: str, **fields: Any) -> None:
    with owner_role(db_session):
        file_asset = db_session.get(FileAsset, uuid.UUID(file_id))
        assert file_asset is not None
        for name, value in fields.items():
            setattr(file_asset, name, value)
        db_session.add(file_asset)
        db_session.commit()


def test_a_job_whose_file_became_unreadable_after_queueing_copies_nothing(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.models.base import utcnow

    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", bundle_bytes(), "application/gzip")
    location = _start(admin_client, model["id"], file_id).headers["location"]
    _change_file(db_session, file_id, deleted_at=utcnow())

    run_queued_bundle_jobs()
    failed = _poll(admin_client, location)

    assert failed["status"] == "failed"
    assert failed["error"]["status"] == 404
    assert failed["bytes_done"] == 0
    assert _model_versions(db_session, model["id"]) == []


def test_a_source_longer_than_its_recorded_size_stops_at_that_size(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    payload = bundle_bytes()
    model = create_video_model(admin_client, project)
    file_id = upload_file(admin_client, project, "b.tar.gz", payload, "application/gzip")
    _change_file(db_session, file_id, size_bytes=len(payload) // 2)

    location = _start(admin_client, model["id"], file_id).headers["location"]
    run_queued_bundle_jobs()
    failed = _poll(admin_client, location)

    assert failed["status"] == "failed"
    assert failed["error"]["code"] == "bundle_size_mismatch"
    assert failed["bytes_done"] <= len(payload) // 2
    assert _model_versions(db_session, model["id"]) == []
