"""Regression tests for abandoned model inference recovery scoping."""

from __future__ import annotations

import contextlib
import uuid
from types import SimpleNamespace

import pytest

from backend.modules.object_storage.tenant_scoped import (
    TenantScopedBackend,
    UnscopedAccessError,
    current_storage_scope_prefix,
)
from backend.workers import model_inference_recovery as recovery

pytestmark = pytest.mark.unit


class _FakeInnerStorage:
    def __init__(self) -> None:
        self.puts: list[tuple[str, bytes, str | None]] = []

    def put(self, key: str, data: bytes, *, content_type: str | None = None):
        self.puts.append((key, data, content_type))
        return SimpleNamespace(key=key, size=len(data), content_type=content_type)


class _FakeSession:
    def __init__(self, request: SimpleNamespace | None) -> None:
        self._request = request
        self.committed = False

    def exec(self, _stmt):
        req = self._request

        class _Result:
            def one_or_none(self_inner):
                if req is None:
                    return None
                return (req.tenant_id, req.project_id, req.status)

        return _Result()

    def get(self, _model, _pk):
        return self._request

    def add(self, obj) -> None:
        self._request = obj

    def commit(self) -> None:
        self.committed = True


def test_fail_abandoned_inference_scopes_evidence_write_to_request_tenant(monkeypatch) -> None:
    request_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    request = SimpleNamespace(
        id=request_id,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        status="running",
        output_object_key=None,
        output_sha256=None,
        output_size_bytes=None,
        completed_at=None,
        terminal_error_code=None,
        terminal_error_message=None,
    )
    fake_session = _FakeSession(request)
    inner = _FakeInnerStorage()
    scoped_storage = TenantScopedBackend(inner)

    @contextlib.contextmanager
    def _session_ctx():
        yield fake_session

    monkeypatch.setattr(recovery.runtime, "get_session", _session_ctx)
    monkeypatch.setattr(recovery, "get_object_storage", lambda: scoped_storage)

    # Invoke underlying function directly (bypassing Dramatiq broker wrapper,
    # keeping _with_model_inference_branch unexercised here since branch_id=None).
    with pytest.raises(UnscopedAccessError):
        current_storage_scope_prefix()
    recovery.fail_abandoned_inference.fn.__wrapped__(str(request_id))

    assert len(inner.puts) == 1
    written_key, written_bytes, content_type = inner.puts[0]
    assert written_key.startswith(f"tenants/{tenant_id}/models/inference/{request_id}/failure-")
    assert content_type == "text/plain"
    assert request.status == "failed"
    assert request.terminal_error_code == "inference_execution_interrupted"
    assert request.output_size_bytes == len(written_bytes)
    assert fake_session.committed is True


def test_fail_abandoned_inference_skips_storage_write_when_not_running(monkeypatch) -> None:
    request_id = uuid.uuid4()
    request = SimpleNamespace(
        id=request_id,
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        status="succeeded",
    )
    fake_session = _FakeSession(request)
    inner = _FakeInnerStorage()
    scoped_storage = TenantScopedBackend(inner)

    @contextlib.contextmanager
    def _session_ctx():
        yield fake_session

    monkeypatch.setattr(recovery.runtime, "get_session", _session_ctx)
    monkeypatch.setattr(recovery, "get_object_storage", lambda: scoped_storage)

    recovery.fail_abandoned_inference.fn.__wrapped__(str(request_id))

    assert inner.puts == []
    assert fake_session.committed is False
