"""Transfer APIs persist queue failures and cancellation without exposing captured content."""

import pytest

from backend.tests.api.apps.test_library_api import _authenticate, _base, _document
from backend.workers.library_transfers import run_library_transfer


@pytest.mark.parametrize("dispatch_failure", [False, True])
def test_transfer_api_queue_status_cancellation_and_metadata_safe_failure(
    monkeypatch, client, db_session, project, admin_user, dispatch_failure
):
    _authenticate(client, admin_user)
    source = _document(db_session, project, "Original source")
    dispatched = []

    def enqueue(**options):
        if dispatch_failure:
            raise IOError("Private provider detail must not reach the caller")
        dispatched.append(options)

    monkeypatch.setattr(run_library_transfer, "send_with_options", enqueue)
    response = client.post(
        _base(project) + "/transfers",
        json={"operation": "download", "items": [{"type": "document", "id": str(source.id)}]},
    )
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["state"] == ("failed" if dispatch_failure else "queued")
    assert "binding" not in job and "request" not in job and "Original source" not in response.text
    assert not job["downloadable"] and job["current_label"] is None
    if dispatch_failure:
        assert job["error"] == "The worker queue is unavailable. Start the transfer again."
        assert "Private provider" not in response.text
    else:
        assert dispatched == [{"args": (job["id"],), "tenant_id": str(project.tenant_id)}]
        cancelled = client.post(_base(project) + "/transfers/" + job["id"] + "/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["state"] == "cancelled"
    status = client.get(_base(project) + "/transfers/" + job["id"])
    assert status.status_code == 200, status.text
    assert status.json()["state"] == ("failed" if dispatch_failure else "cancelled")
    missing_archive = client.get(_base(project) + "/transfers/" + job["id"] + "/download")
    assert missing_archive.status_code == 404, missing_archive.text
