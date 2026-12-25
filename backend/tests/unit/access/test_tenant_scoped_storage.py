"""Unit tests for the tenant-scoped object storage wrapper."""

from __future__ import annotations

import io
import tempfile
import uuid
from contextlib import nullcontext
from pathlib import Path

import pytest

from backend.core.middleware.tenant_context import _current_tenant_id
from backend.modules.object_storage.base import (
    InvalidObjectKeyError,
    ObjectNotFoundError,
    ObjectStorageError,
)
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.quota import (
    HEALTH_PROBE_TENANT_ID,
    ResourceStorageQuotaBackend,
    StorageQuotaExceededError,
)
from backend.modules.object_storage.tenant_scoped import (
    TenantScopedBackend,
    UnscopedAccessError,
    project_storage_scope,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def local_backend():
    with tempfile.TemporaryDirectory() as tmp:
        yield LocalFilesystemBackend(tmp, signing_secret="test-signing-secret-32-chars")


@pytest.fixture
def scoped(local_backend):
    return TenantScopedBackend(local_backend)


class _ContextVarSetter:
    """Helper for tests: enter sets the contextvar, exit resets it."""

    def __init__(self, tenant_id):
        self.tenant_id = tenant_id
        self._token = None

    def __enter__(self):
        self._token = _current_tenant_id.set(self.tenant_id)
        return self.tenant_id

    def __exit__(self, *_):
        _current_tenant_id.reset(self._token)


class TestScopedKeys:
    def test_tenantless_projects_have_distinct_explicit_namespaces(self, scoped) -> None:
        first = uuid.uuid4()
        second = uuid.uuid4()

        with project_storage_scope(None, first):
            scoped.put("files/evidence.txt", b"first")
        with project_storage_scope(None, second):
            assert scoped.exists("files/evidence.txt") is False
            scoped.put("files/evidence.txt", b"second")
        with project_storage_scope(None, first):
            assert scoped.get("files/evidence.txt") == b"first"
        with project_storage_scope(None, second):
            assert scoped.get("files/evidence.txt") == b"second"

    def test_put_under_tenant_a_invisible_to_tenant_b(self, scoped, local_backend) -> None:
        a = uuid.uuid4()
        b = uuid.uuid4()
        with _ContextVarSetter(a):
            scoped.put("user-uploads/foo.txt", b"a-data")
        with _ContextVarSetter(b):
            assert scoped.exists("user-uploads/foo.txt") is False
            with pytest.raises(ObjectNotFoundError):
                scoped.get("user-uploads/foo.txt")
        # Tenant A still sees its own.
        with _ContextVarSetter(a):
            assert scoped.get("user-uploads/foo.txt") == b"a-data"

    def test_put_returns_logical_key_not_scoped_key(self, scoped) -> None:
        # Caller passed ``foo/bar``; the StoredObject they get back
        # carries that exact key, not ``tenants/<id>/foo/bar``.
        with _ContextVarSetter(uuid.uuid4()):
            result = scoped.put("foo/bar", b"data")
            assert result.key == "foo/bar"

    def test_inner_storage_uses_prefixed_key(self, scoped, local_backend) -> None:
        # Verify the on-disk layout is the tenant-prefixed shape
        # by querying the inner backend directly.
        tenant = uuid.uuid4()
        with _ContextVarSetter(tenant):
            scoped.put("doc.txt", b"hello")
        # The wrapped backend has the prefix; inspect via its list.
        keys = list(local_backend.list(""))
        assert f"tenants/{tenant}/doc.txt" in keys
        # And the bare key is NOT at the root.
        assert "doc.txt" not in keys

    def test_download_to_preserves_tenant_scope(self, scoped) -> None:
        tenant = uuid.uuid4()
        with _ContextVarSetter(tenant):
            scoped.put("doc.txt", b"hello")
            destination = io.BytesIO()
            assert scoped.download_to("doc.txt", destination) == 5
        assert destination.getvalue() == b"hello"


class TestUnscopedAccess:
    def test_put_without_context_fails(self, scoped) -> None:
        with _ContextVarSetter(None):
            with pytest.raises(UnscopedAccessError):
                scoped.put("foo", b"data")

    def test_get_without_context_fails(self, scoped) -> None:
        with _ContextVarSetter(None):
            with pytest.raises(UnscopedAccessError):
                scoped.get("foo")

    def test_delete_without_context_fails(self, scoped) -> None:
        with _ContextVarSetter(None):
            with pytest.raises(UnscopedAccessError):
                scoped.delete("foo")

    def test_exists_without_context_fails(self, scoped) -> None:
        with _ContextVarSetter(None):
            with pytest.raises(UnscopedAccessError):
                scoped.exists("foo")

    def test_list_without_context_fails(self, scoped) -> None:
        with _ContextVarSetter(None):
            with pytest.raises(UnscopedAccessError):
                # ``list`` is a generator — must consume to trigger.
                list(scoped.list())


class TestList:
    def test_list_scoped_to_current_tenant(self, scoped) -> None:
        a = uuid.uuid4()
        b = uuid.uuid4()
        with _ContextVarSetter(a):
            scoped.put("docs/a1.txt", b"x")
            scoped.put("docs/a2.txt", b"x")
        with _ContextVarSetter(b):
            scoped.put("docs/b1.txt", b"x")
        with _ContextVarSetter(a):
            keys = sorted(scoped.list("docs/"))
            # Only A's keys; B's row is NOT in the list. And keys
            # are LOGICAL — no ``tenants/...`` prefix leaks out.
            assert keys == ["docs/a1.txt", "docs/a2.txt"]

    def test_list_empty_prefix_lists_only_current_tenant(self, scoped) -> None:
        a = uuid.uuid4()
        b = uuid.uuid4()
        with _ContextVarSetter(a):
            scoped.put("a-only", b"x")
        with _ContextVarSetter(b):
            scoped.put("b-only", b"x")
        with _ContextVarSetter(a):
            assert sorted(scoped.list()) == ["a-only"]

    def test_list_rejects_traversal_in_prefix(self, scoped) -> None:
        with _ContextVarSetter(uuid.uuid4()):
            with pytest.raises(ObjectStorageError):
                list(scoped.list("../escape"))

    def test_list_rejects_leading_slash(self, scoped) -> None:
        with _ContextVarSetter(uuid.uuid4()):
            with pytest.raises(ObjectStorageError):
                list(scoped.list("/foo"))


class TestKeyValidation:
    def test_invalid_key_caught_before_tenant_lookup(self, scoped) -> None:
        # Bad keys fail with InvalidObjectKeyError regardless of
        # tenant context — validating logical keys before scoping
        # gives a clean error even when the contextvar is None.
        with _ContextVarSetter(None):
            with pytest.raises(InvalidObjectKeyError):
                scoped.put("../escape", b"x")

    def test_key_with_traversal_rejected(self, scoped) -> None:
        with _ContextVarSetter(uuid.uuid4()):
            with pytest.raises(InvalidObjectKeyError):
                scoped.put("foo/../bar", b"x")


class TestHealthCheck:
    def test_health_check_works_without_request_context(self, scoped, local_backend) -> None:
        # Admin probe runs at startup with no contextvar set —
        # health_check uses a synthetic sentinel UUID instead of
        # raising UnscopedAccessError.
        token = _current_tenant_id.set(None)
        try:
            health = scoped.health_check()
            assert health.writable is True
            assert "tenant_scoped" in health.backend_type
        finally:
            _current_tenant_id.reset(token)
        # And the probe key was cleaned up — not visible in the
        # inner backend's listing.
        leftover = [k for k in local_backend.list("") if "health_probe" in k]
        assert leftover == []

    def test_health_check_bypasses_only_reserved_tenant_quota_probe(
        self,
        local_backend,
        db_session,
    ) -> None:
        quota = ResourceStorageQuotaBackend(local_backend, tenant_scoped=True)
        scoped = TenantScopedBackend(quota)

        with _ContextVarSetter(None):
            health = scoped.health_check()

        assert health.writable is True
        assert list(local_backend.list("")) == []

        with _ContextVarSetter(HEALTH_PROBE_TENANT_ID):
            with pytest.raises(StorageQuotaExceededError):
                quota.put(
                    f"tenants/{HEALTH_PROBE_TENANT_ID}/not-the-health-probe",
                    b"must remain quota controlled",
                )

    def test_health_check_failure_doesnt_leak_inner_error_message(self, scoped) -> None:
        # Replace inner with a backend whose put always raises; the
        # health response should report ``writable=False`` with a
        # generic error label, not the exception's message text.
        class _Broken:
            def put(self, *a, **kw):
                raise RuntimeError("inner secret cred: AKIA1234567890")

            def get(self, *a, **kw):
                raise RuntimeError()

            def delete(self, *a, **kw):
                pass

        # We construct a TenantScopedBackend over a partial mock
        # (only put/get/delete needed for health). The wrapper
        # surfaces only the exception class name, not its message.
        scoped._inner = _Broken()  # type: ignore[assignment]
        token = _current_tenant_id.set(None)
        try:
            health = scoped.health_check()
            assert health.writable is False
            # Class name is fine; the secret-bearing message must NOT leak.
            assert "AKIA" not in (health.error or "")
            assert "RuntimeError" in (health.error or "")
        finally:
            _current_tenant_id.reset(token)


class TestStripPrefixInvariant:
    def test_strip_prefix_raises_on_unexpected_inner_key(self, scoped) -> None:
        # /security regression: if the inner backend ever returns
        # a key that doesn't start with the expected tenant prefix,
        # the wrapper must RAISE rather than yield the cross-tenant
        # key to the caller (information-disclosure path).
        with pytest.raises(ObjectStorageError) as exc_info:
            scoped._strip_prefix(
                "tenants/00000000-0000-0000-0000-000000000000/foo.txt",
                "tenants/11111111-1111-1111-1111-111111111111/",
            )
        assert "invariant violation" in str(exc_info.value)


class TestUUIDValidation:
    def test_non_uuid_in_contextvar_rejected(self, scoped) -> None:
        # Defense-in-depth: if a future bug stuffs a non-UUID
        # string into the contextvar (which is typed Optional[UUID]
        # but type erasure could let it through), every operation
        # rejects rather than building a malformed key prefix.
        token = _current_tenant_id.set("not-a-uuid")  # type: ignore[arg-type]
        try:
            with pytest.raises(ObjectStorageError):
                scoped.put("foo", b"x")
        finally:
            _current_tenant_id.reset(token)


class TestUsage:
    def test_usage_label_is_tenant_scoped(self, scoped) -> None:
        usage = scoped.usage()
        assert "tenant_scoped" in usage.backend_type


class TestFactoryWiring:
    def test_setting_off_returns_unwrapped(self) -> None:
        # Default settings: object_storage_tenant_scoped=False
        # → factory returns the bare backend (or encrypted wrapper).
        from backend.config import Settings
        from backend.modules.object_storage.factory import get_object_storage

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Settings(
                secret_key="test-secret-key-32-bytes-or-longer-test-test",
                object_storage_backend="local",
                object_storage_local_root=str(Path(tmp)),
                object_storage_tenant_scoped=False,
            )
            backend = get_object_storage(cfg)
            assert not isinstance(backend, TenantScopedBackend)

    def test_setting_on_wraps_in_tenant_scoped(self) -> None:
        from backend.config import Settings
        from backend.modules.object_storage.factory import get_object_storage

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Settings(
                secret_key="test-secret-key-32-bytes-or-longer-test-test",
                object_storage_backend="local",
                object_storage_local_root=str(Path(tmp)),
                object_storage_tenant_scoped=True,
            )
            backend = get_object_storage(cfg)
            assert isinstance(backend, TenantScopedBackend)

    def test_tenantless_project_write_passes_full_factory_stack(self) -> None:
        from backend.config import Settings
        from backend.modules.object_storage.factory import get_object_storage

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Settings(
                secret_key="test-secret-key-32-bytes-or-longer-test-test",
                object_storage_backend="local",
                object_storage_local_root=str(Path(tmp)),
                object_storage_tenant_scoped=True,
            )
            project_id = uuid.uuid4()
            backend = get_object_storage(cfg)

            with project_storage_scope(None, project_id):
                backend.put("files/evidence.txt", b"complete evidence")
                assert backend.get("files/evidence.txt") == b"complete evidence"

            physical = LocalFilesystemBackend(tmp)
            assert list(physical.list("")) == [
                f"tenantless-projects/{project_id}/files/evidence.txt"
            ]


class TestTenantQuota:
    def test_tenant_limit_is_enforced_on_the_physical_prefix(
        self,
        db_session,
        local_backend,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.models.tenants.tenants import Tenant
        from backend.modules.tenants.settings import TenantSettings, update_settings

        tenant = Tenant(name="Storage limited", slug="storage-limited")
        db_session.add(tenant)
        db_session.commit()
        db_session.refresh(tenant)
        update_settings(
            db_session,
            tenant.id,
            settings=TenantSettings(max_storage_gb=0),
        )
        db_session.commit()
        monkeypatch.setattr(
            "backend.modules.object_storage.capacity.get_control_session",
            lambda: nullcontext(db_session),
        )

        quota = ResourceStorageQuotaBackend(local_backend, tenant_scoped=True)
        scoped = TenantScopedBackend(quota)
        with _ContextVarSetter(tenant.id):
            with pytest.raises(StorageQuotaExceededError, match="capacity exceeded"):
                scoped.put("document.txt", b"complete content")

        assert list(local_backend.list(f"tenants/{tenant.id}/")) == []
