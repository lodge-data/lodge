"""A connection-level failure retries the upload check from its staged parts."""

import uuid
from hashlib import sha256
from types import SimpleNamespace

import pytest
from azure.core.exceptions import ServiceResponseError
from sqlalchemy.exc import OperationalError

from backend.models.file_asset import FileAsset
from backend.models.file_upload_sessions import FileUploadSession
from backend.modules.object_storage.base import ObjectStorageError
from backend.tests.api.apps.test_file_chunked_upload import _open_session  # noqa: F401
from backend.tests.api.apps.test_file_upload_finalization import staged, url
from backend.tests.support.file_upload_worker import exhaust_retries
from backend.tests.support.file_upload_worker import worker as worker
from backend.workers.documents import file_upload

pytestmark = pytest.mark.integration


def finalizing(client, project):
    identifier = staged(client, project)
    assert client.post(url(project, identifier) + "/finalize").status_code == 202
    return uuid.UUID(identifier)


def fail_first(monkeypatch, name, errors):
    """Make ``file_upload.<name>`` raise each queued error once, then behave."""
    original = getattr(file_upload, name)

    def flaky(*args, **kwargs):
        if errors:
            raise errors.pop(0)
        return original(*args, **kwargs)

    monkeypatch.setattr(file_upload, name, flaky)


def row(db_session, identifier):
    db_session.expire_all()
    return db_session.get(FileUploadSession, identifier)


def test_timeout_queues_a_retry_that_saves_the_exact_bytes(
    admin_client, project, worker, db_session, monkeypatch
):
    identifier = finalizing(admin_client, project)
    fail_first(monkeypatch, "create_verified_stream_file_asset", [TimeoutError("timed out")])

    assert file_upload.execute_upload(identifier) is True

    queued = row(db_session, identifier)
    assert queued.status == "finalizing" and queued.lease_token is None
    assert queued.phase == "Retrying after a connection problem"
    assert queued.attempt_count == 1 and queued.error_message is None
    retries = queued.finalization_context["transient_retries"]
    assert [(r["type"], r["message"], r["attempt"]) for r in retries] == [
        ("TimeoutError", "timed out", 1)
    ]
    progress = admin_client.get(url(project, identifier)).json()
    assert progress["status"] == "finalizing" and "transient_retries" not in progress

    assert file_upload.execute_upload(identifier) is False

    progress = admin_client.get(url(project, identifier)).json()
    assert progress["status"] == "completed", progress
    saved = db_session.get(FileAsset, uuid.UUID(progress["file_id"]))
    assert saved.content_hash == sha256(b"a complete game").hexdigest()


def test_wrapped_storage_timeout_is_retried(admin_client, project, worker, db_session, monkeypatch):
    wrapped = ObjectStorageError("Azure download failed")
    wrapped.__cause__ = ServiceResponseError("Connection aborted")
    identifier = finalizing(admin_client, project)
    fail_first(monkeypatch, "create_verified_stream_file_asset", [wrapped])

    assert file_upload.execute_upload(identifier) is True
    assert file_upload.execute_upload(identifier) is False

    assert row(db_session, identifier).status == "completed"


def test_repeated_timeouts_stop_at_the_attempt_cap_and_keep_the_error(
    admin_client, project, worker, db_session, monkeypatch
):
    identifier = finalizing(admin_client, project)
    stalls = [TimeoutError(f"stall {n}") for n in range(file_upload.KIND.max_attempts)]
    fail_first(monkeypatch, "create_verified_stream_file_asset", stalls)

    exhaust_retries(identifier, TimeoutError)

    failed = row(db_session, identifier)
    assert failed.status == "failed" and failed.attempt_count == file_upload.KIND.max_attempts
    assert failed.error_message.startswith("File could not be checked or saved (TimeoutError)")
    context = failed.finalization_context
    assert [r["message"] for r in context["transient_retries"]] == ["stall 0", "stall 1"]
    assert context["last_failure"]["message"] == "stall 2"


def test_finalizing_again_after_the_cap_starts_fresh_attempts(
    admin_client, project, worker, db_session, monkeypatch
):
    identifier = finalizing(admin_client, project)
    stalls = [TimeoutError("stall") for _ in range(file_upload.KIND.max_attempts)]
    fail_first(monkeypatch, "create_verified_stream_file_asset", stalls)
    exhaust_retries(identifier, TimeoutError)

    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    assert file_upload.execute_upload(identifier) is False

    assert row(db_session, identifier).status == "completed"


def test_a_real_error_fails_at_once_with_its_text_recorded(
    admin_client, project, worker, db_session, monkeypatch
):
    identifier = finalizing(admin_client, project)
    fail_first(monkeypatch, "create_verified_stream_file_asset", [ValueError("bad header")])

    with pytest.raises(ValueError, match="bad header"):
        file_upload.execute_upload(identifier)

    failed = row(db_session, identifier)
    assert failed.status == "failed" and failed.attempt_count == 1
    assert "transient_retries" not in failed.finalization_context
    assert failed.finalization_context["last_failure"]["type"] == "ValueError"


def test_cancel_during_a_timeout_cancels_instead_of_retrying(
    admin_client, project, worker, db_session, monkeypatch
):
    identifier = finalizing(admin_client, project)
    fail_first(monkeypatch, "create_verified_stream_file_asset", [TimeoutError("timed out")])
    classify = file_upload.is_transient_failure

    def cancelled_while_classifying(error, **kwargs):
        # The cancel lands after the failed save's transaction has closed, as
        # it would from a separate request connection in production.
        assert admin_client.delete(url(project, str(identifier))).status_code == 204
        return classify(error, **kwargs)

    monkeypatch.setattr(file_upload, "is_transient_failure", cancelled_while_classifying)

    assert file_upload.execute_upload(identifier) is False

    cancelled = row(db_session, identifier)
    assert cancelled.status == "aborted" and cancelled.file_id is None
    assert "transient_retries" not in (cancelled.finalization_context or {})


@pytest.fixture
def cloud_scan(monkeypatch):
    """Route large files through a fake Defender quarantine that counts copies."""
    from backend.config import settings
    from backend.core.security import azure_malware
    from backend.tests.unit.access.test_azure_malware import Blob

    blob = Blob(["No threats found"] * 4)
    copy = blob.upload_blob
    blob.copies = 0

    def counted_copy(*args, **kwargs):
        blob.copies += 1
        return copy(*args, **kwargs)

    blob.upload_blob = counted_copy
    blob.download_blob = lambda **options: SimpleNamespace(chunks=lambda: iter([blob.payload]))
    service = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(azure_malware, "_quarantine_blob", lambda *args: (service, blob))
    monkeypatch.setattr(file_upload, "MAX_SCAN_BYTES", 1)
    monkeypatch.setattr(settings, "malware_large_file_backend", "azure_defender")
    monkeypatch.setattr(settings, "malware_scan_required", True)
    return blob


def test_save_timeout_after_a_clean_scan_reuses_the_scanner_copy(
    admin_client, project, worker, db_session, monkeypatch, cloud_scan
):
    identifier = finalizing(admin_client, project)
    assert file_upload.execute_upload(identifier) is True  # copied, waiting for a verdict
    fail_first(monkeypatch, "create_verified_stream_file_asset", [TimeoutError("timed out")])

    assert file_upload.execute_upload(identifier) is True
    assert file_upload.execute_upload(identifier) is False

    assert row(db_session, identifier).status == "completed"
    assert cloud_scan.copies == 1


def test_lost_checkpoint_after_the_scanner_copy_keeps_that_copy(
    admin_client, project, worker, db_session, monkeypatch, cloud_scan
):
    identifier = finalizing(admin_client, project)
    lost = OperationalError("UPDATE", {}, Exception("server closed the connection"))
    fail_first(monkeypatch, "defer_run", [lost])

    assert file_upload.execute_upload(identifier) is True

    queued = row(db_session, identifier)
    assert queued.finalization_context["pending_scan"]["blob_name"] == cloud_scan.blob_name
    assert cloud_scan.deleted is False
    assert file_upload.execute_upload(identifier) is False
    assert row(db_session, identifier).status == "completed"
    assert cloud_scan.copies == 1
