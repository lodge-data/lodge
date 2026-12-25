"""The real upload actor advertises work to the deployment drain gate."""

import uuid

import pytest

from backend.core.ops import drain_lease
from backend.tests.unit.misc.test_drain_lease import _FakeRedis
from backend.workers import runtime
from backend.workers.documents import file_upload

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("fails", [False, True])
def test_actor_holds_an_attributed_non_handoff_lease_until_work_exits(monkeypatch, fails):
    redis = _FakeRedis()
    monkeypatch.setattr(drain_lease, "_redis_client", lambda: redis)
    monkeypatch.setattr(drain_lease.socket, "gethostname", lambda: "upload-worker")
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    identifier = str(uuid.uuid4())

    def execute(run_id):
        assert str(run_id) == identifier
        assert list(redis.keys.values()) == [f"upload={identifier} host=upload-worker"]
        assert next(iter(redis.keys)).startswith("job:active:file-upload:")
        if fails:
            raise RuntimeError("Worker failed")
        return False

    monkeypatch.setattr(file_upload, "execute_upload", execute)
    if fails:
        with pytest.raises(RuntimeError, match="Worker failed"):
            file_upload.finalize_file_upload.fn(identifier)
    else:
        file_upload.finalize_file_upload.fn(identifier)
    assert not redis.keys
    assert len(redis.deleted) == 1
