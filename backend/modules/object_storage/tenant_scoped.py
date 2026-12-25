"""Tenant-scoped object storage wrapper.

Wraps any :class:`ObjectStorageBackend` and prefixes every key
with ``tenants/{tenant_id}/`` before delegating to the inner
backend. The tenant id comes from the per-request tenant contextvar
(``backend.core.middleware.tenant_context.get_tenant_id``).

**Why a wrapper, not a separate backend per tenant**: same reason
the at-rest encryption is a wrapper — one storage substrate (one S3
bucket, one local FS root, one filesystem mount) keeps operator
ops simple while logical isolation lives at the key-prefix layer.
True per-tenant buckets (`s3://acme-research-prod`) are reserved
for compliance scenarios that explicitly require physical
isolation; the wrapper composes with that change rather than
blocking it.

**Design properties**:

- **Fail closed when unscoped**: an operation needs either a tenant context or
  an explicit, verified tenantless-project context. Tenantless projects use a
  project-specific prefix rather than the legacy flat keyspace. A codepath that
  forgets both contexts cannot read or write blobs.
- **list() is automatically tenant-scoped**: the prefix is
  prepended to the caller's prefix, and returned keys have the
  scoping prefix stripped so the caller sees logical keys (no
  ``tenants/...`` leakage into application code).
- **health_check uses a per-call tenant context**: the probe key
  is always ``.health_probe`` against the inner backend with the
  tenant prefix applied, so a probe at admin-startup time (no
  contextvar set) correctly fails closed rather than touching a
  flat ``.health_probe`` key.
- **generate_download_url** scopes the key before delegating —
  signed URLs from S3 / the local verify endpoint resolve to the
  tenant-prefixed object.
"""

from __future__ import annotations

import re
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from typing import IO, TYPE_CHECKING, Iterator, Optional, Union

if TYPE_CHECKING:
    from backend.modules.object_storage.range_reader import RangeReader

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.modules.object_storage.base import (
    ObjectStorageBackend,
    ObjectStorageError,
    ObjectStorageHealth,
    StorageUsage,
    StoredObject,
    validate_object_key,
)
from backend.modules.object_storage.quota import HEALTH_PROBE_KEY, HEALTH_PROBE_TENANT_ID

# UUID-shape sanity. The contextvar is typed as ``Optional[uuid.UUID]``
# so we already know any non-None value is a valid UUID, but the
# regex defense-in-depth catches a future code path that ever
# stuffs a non-UUID string into the contextvar — that string would
# otherwise become part of the key prefix on disk.
_TENANT_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_PREFIX_TEMPLATE = "tenants/{tenant_id}/"
_PROJECT_PREFIX_TEMPLATE = "tenantless-projects/{project_id}/"
_current_tenantless_project_id: ContextVar[uuid.UUID | None] = ContextVar(
    "lodge_tenantless_storage_project_id",
    default=None,
)


@contextmanager
def project_storage_scope(
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> Iterator[None]:
    """Bind storage to a verified tenant or one tenantless project."""

    project_token = _current_tenantless_project_id.set(project_id if tenant_id is None else None)
    try:
        with tenant_scope(tenant_id):
            yield
    finally:
        _current_tenantless_project_id.reset(project_token)


class UnscopedAccessError(ObjectStorageError):
    """Raised by :class:`TenantScopedBackend` when an operation
    fires with no tenant_id in the contextvar.

    Distinct from generic ``ObjectStorageError`` so a caller can
    catch "wrong context" separately from "backend down" and
    surface a 401/403 instead of 500."""


def _tenant_prefix(tenant_id: uuid.UUID) -> str:
    """Build ``tenants/{tenant_id}/`` after re-validating the UUID
    shape. The contextvar's type already constrains this; the
    regex check is belt-and-suspenders against a future bug that
    bypasses the type system."""
    rendered = str(tenant_id)
    if not _TENANT_ID_RE.fullmatch(rendered):
        # Should be unreachable given the contextvar type. Raising
        # rather than silently using the malformed value keeps the
        # invariant explicit if a future contextvar setter
        # bypasses validation.
        raise ObjectStorageError(f"tenant_id contextvar holds non-UUID value: {rendered!r}")
    return _PREFIX_TEMPLATE.format(tenant_id=rendered)


def _scope_prefix() -> str:
    tenant_id = get_tenant_id()
    if tenant_id is not None:
        return _tenant_prefix(tenant_id)
    project_id = _current_tenantless_project_id.get()
    if project_id is not None:
        return _PROJECT_PREFIX_TEMPLATE.format(project_id=project_id)
    raise UnscopedAccessError("no tenant or tenantless-project storage scope is active")


def current_storage_scope_prefix() -> str:
    """Return the physical prefix for the active verified storage scope.

    Inner policy wrappers use this to validate the key produced by
    :class:`TenantScopedBackend`. Keeping the lookup here prevents quota code
    from accepting an arbitrary caller-supplied ``tenantless-projects/`` key.
    """

    return _scope_prefix()


class TenantScopedBackend(ObjectStorageBackend):
    """Prefix every key with the current tenant or tenantless project id.

    The wrapper is composable with :class:`EncryptingBackend` —
    typical production stack is::

        TenantScopedBackend(EncryptingBackend(S3Backend(...), ChunkedAesGcmCipher(...)))

    Order matters: tenant scoping happens at the outermost layer
    so the inner encrypted ciphertext lives at a tenant-scoped
    key, not at a flat key with tenant_id baked into the
    plaintext metadata.
    """

    def __init__(self, inner: ObjectStorageBackend) -> None:
        if inner is None:
            raise ObjectStorageError("TenantScopedBackend requires an inner backend")
        self._inner = inner
        # Cache the inner type label at construction so health /
        # usage reports don't probe the inner backend repeatedly
        # to resolve its name. Same pattern as EncryptingBackend.
        self._inner_label = type(inner).__name__

    @property
    def inner(self) -> ObjectStorageBackend:
        """Read-only handle to the wrapped backend. Exposed for
        admin tooling that needs to bypass tenant scoping (e.g.,
        cross-tenant migration scripts) — never use this from
        application request paths."""
        return self._inner

    def _scope(self, key: str) -> str:
        """Return ``tenants/{tenant_id}/{key}`` after validating
        the caller's key shape and resolving the tenant from the
        contextvar.

        Raises :class:`UnscopedAccessError` unless the caller bound either a
        tenant or a verified tenantless project.
        """
        # Validate the LOGICAL key first — the same rules apply
        # whether we're scoping it or not, and validating before
        # we know the tenant gives the caller a clean error if
        # they passed garbage regardless of context.
        validate_object_key(key)
        return _scope_prefix() + key

    def _strip_prefix(self, full_key: str, prefix: str) -> str:
        """Strip ``prefix`` from a key returned by the inner
        backend's ``list()``. Returns the logical key the caller
        sees. If the prefix doesn't match — which shouldn't happen
        because we filtered the inner list with this exact prefix
        — that's an invariant violation worth raising, not silently
        leaking the cross-tenant key to the caller (who would
        otherwise log it / display it before bouncing on a follow-
        up get()). /security finding fixed pre-merge."""
        if full_key.startswith(prefix):
            return full_key[len(prefix) :]
        raise ObjectStorageError(
            f"inner backend returned key {full_key!r} that does not start "
            f"with expected tenant prefix {prefix!r}; this is an invariant "
            "violation in the storage layer (cross-tenant leak risk)"
        )

    def put(
        self,
        key: str,
        data: Union[bytes, IO[bytes]],
        *,
        content_type: Optional[str] = None,
    ) -> StoredObject:
        scoped = self._scope(key)
        result = self._inner.put(scoped, data, content_type=content_type)
        # Return the LOGICAL key to the caller — they passed
        # ``user-uploads/foo.txt``, they should see that back.
        return StoredObject(
            key=key,
            size=result.size,
            content_type=result.content_type,
        )

    def get(self, key: str) -> bytes:
        return self._inner.get(self._scope(key))

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        return self._inner.download_to(self._scope(key), destination)

    def range_reader(self, key: str) -> RangeReader:
        return self._inner.range_reader(self._scope(key))

    def download_range_to(
        self, key: str, destination: IO[bytes], *, offset: int, length: int
    ) -> int:
        return self._inner.download_range_to(
            self._scope(key), destination, offset=offset, length=length
        )

    def stored_size(self, key: str) -> int:
        return self._inner.stored_size(self._scope(key))

    def delete(self, key: str) -> None:
        self._inner.delete(self._scope(key))

    def exists(self, key: str) -> bool:
        return self._inner.exists(self._scope(key))

    def list(self, prefix: str = "") -> Iterator[str]:
        # ``prefix=""`` is the legitimate "list everything in this scope"
        # call. It must not collapse to the inner backend's empty prefix.
        scope_prefix = _scope_prefix()
        # Don't validate prefix as a full key (a bare ``""`` would
        # fail validation) — but reject anything that could escape
        # the scope. The empty string is fine; everything else is
        # treated as a path prefix and must not contain traversal.
        if prefix:
            if prefix.startswith("/"):
                raise ObjectStorageError(f"list prefix must not start with '/': {prefix!r}")
            if "\\" in prefix or "\x00" in prefix or ".." in prefix.split("/"):
                raise ObjectStorageError(f"list prefix is unsafe: {prefix!r}")
        full_prefix = scope_prefix + prefix
        for full_key in self._inner.list(full_prefix):
            yield self._strip_prefix(full_key, scope_prefix)

    def generate_download_url(
        self,
        key: str,
        *,
        expires_in_seconds: int = 300,
    ) -> str:
        return self._inner.generate_download_url(
            self._scope(key),
            expires_in_seconds=expires_in_seconds,
        )

    def usage_for_prefix(self, prefix: str, *, complete: bool = False) -> StorageUsage:
        tenant_id = get_tenant_id()
        if tenant_id is None:
            raise UnscopedAccessError("Tenant context is required for storage usage")
        if not prefix:
            from backend.modules.object_storage.usage import tenant_storage_usage

            return tenant_storage_usage(self._inner, tenant_id, complete=complete)
        if prefix:
            validate_object_key(prefix.rstrip("/"))
        return self._inner.usage_for_prefix(_tenant_prefix(tenant_id) + prefix, complete=complete)

    def usage(self, *, complete: bool = False) -> StorageUsage:
        # Aggregate usage at the inner backend covers ALL tenants —
        # a per-tenant usage walk would require iterating the tenant
        # prefix, which is O(objects-in-tenant) and belongs in the
        # metering module. Surface the whole-substrate usage with a
        # label that signals the scoping is logical.
        inner_usage = self._inner.usage(complete=complete)
        return StorageUsage(
            backend_type=f"{self._inner_label}+tenant_scoped",
            total_bytes=inner_usage.total_bytes,
            object_count=inner_usage.object_count,
            reserved_keys_excluded=inner_usage.reserved_keys_excluded,
            truncated=inner_usage.truncated,
        )

    def health_check(self) -> ObjectStorageHealth:
        """Probe a tenant-scoped key under a synthetic context.

        The admin probe runs without an authenticated request, so
        the contextvar is None. We synthesize a fixed health-probe
        UUID, prefix the probe key with it, and round-trip
        directly against the inner backend — bypassing
        :meth:`_scope` so we don't depend on
        :func:`get_tenant_id`. The probe lives at
        ``tenants/00000000-0000-0000-0000-000000000000/.health_probe``,
        which is namespaced enough to never collide with real
        tenant data.
        """
        label = f"{self._inner_label}+tenant_scoped"
        try:
            with tenant_scope(HEALTH_PROBE_TENANT_ID):
                self._inner.put(HEALTH_PROBE_KEY, b"ok")
                data = self._inner.get(HEALTH_PROBE_KEY)
                self._safe_delete(HEALTH_PROBE_KEY)
            if data != b"ok":
                return ObjectStorageHealth(
                    backend_type=label,
                    writable=False,
                    error="probe round-trip mismatch",
                )
            return ObjectStorageHealth(backend_type=label, writable=True)
        except Exception as e:
            self._safe_delete(HEALTH_PROBE_KEY)
            return ObjectStorageHealth(
                backend_type=label,
                writable=False,
                error=type(e).__name__,
            )

    def _safe_delete(self, key: str) -> None:
        try:
            self._inner.delete(key)
        except Exception as exc:
            # Health check must not raise — probe cleanup is
            # best-effort and the next probe will overwrite the
            # blob's bytes. But silently swallowing the failure
            # leaves a phantom key in the substrate that shows up
            # in usage() and list() output indefinitely. Log a
            # WARNING so an operator who notices a stuck
            # ``tenants/00000000-...health_probe`` key can find
            # the original cleanup failure in the log.
            # /security finding fixed pre-merge.
            import logging

            logging.getLogger(__name__).warning(
                "TenantScopedBackend: health probe cleanup failed for key %r: %s",
                key,
                type(exc).__name__,
            )


__all__ = [
    "TenantScopedBackend",
    "UnscopedAccessError",
    "current_storage_scope_prefix",
    "project_storage_scope",
]
