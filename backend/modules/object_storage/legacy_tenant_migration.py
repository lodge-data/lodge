"""Migrate legacy flat object-storage blobs into tenant-scoped storage.

Objects written before ``object_storage_tenant_scoped`` was enabled live at
their logical key with no scope prefix. :class:`TenantScopedBackend` has no
flat fallback, so every row that still points at such a key reads as missing.

The migration is ownership-aware: every object key is reached through the
database row that references it (see ``legacy_tenant_references``), and that
row's tenant (or tenantless project) determines the destination prefix. It
never guesses ownership from a key string, never overwrites an existing scoped
object, never deletes the flat source, and never exposes an unscoped fallback
to application request paths.
"""

from __future__ import annotations

import copy
import tempfile
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.object_storage.base import ObjectStorageBackend, ObjectStorageError
from backend.modules.object_storage.encrypted import EncryptingBackend
from backend.modules.object_storage.metering import MeteredStorageBackend
from backend.modules.object_storage.tenant_scoped import (
    TenantScopedBackend,
    project_storage_scope,
)

CATEGORY_TENANT_LOGOS = "tenant_logos"
CATEGORY_WORKSPACE_THUMBNAILS = "workspace_thumbnails"
CATEGORY_ASSET_AVATARS = "asset_avatars"
CATEGORY_FILES = "files"
CATEGORY_DATATABLES = "datatables"
LEGACY_OBJECT_CATEGORIES: tuple[str, ...] = (
    CATEGORY_TENANT_LOGOS,
    CATEGORY_WORKSPACE_THUMBNAILS,
    CATEGORY_ASSET_AVATARS,
    CATEGORY_FILES,
    CATEGORY_DATATABLES,
)

OUTCOMES: tuple[str, ...] = (
    "already_scoped",
    "legacy_available",
    "missing_both",
    "migrated",
    "failed",
    "rejected",
)


@dataclass(frozen=True)
class LegacyTenantObject:
    """One object key referenced by a live database row.

    ``tenant_id`` and ``project_id`` come from that row. A tenantless project
    (``tenant_id is None``) is migrated into its ``tenantless-projects/``
    namespace, which is what ``project_storage_scope`` reads. ``rejection``
    is set when the row's key or ownership is inconsistent; such an object is
    reported and never copied.
    """

    category: str
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID | None
    owner_id: uuid.UUID
    object_key: str
    content_type: str | None
    rejection: str | None = None


def unmetered_migration_storage(storage: ObjectStorageBackend) -> TenantScopedBackend:
    """Return the scoped stack without per-operation metering.

    An operator repair must not spend the owning tenant's storage-operation
    allowance (an exhausted allowance would refuse the copy halfway) nor bill
    the tenant for it. Tenant scoping, encryption and storage-capacity
    admission are all kept, so a copy is stored, encrypted and capacity-checked
    exactly as an application write would be. An unrecognised composition is
    refused rather than bypassed.
    """

    if not isinstance(storage, TenantScopedBackend):
        raise ObjectStorageError(
            "legacy tenant migration requires object_storage_tenant_scoped=true"
        )
    under_scope = storage.inner
    if isinstance(under_scope, EncryptingBackend):
        if not isinstance(under_scope.inner, MeteredStorageBackend):
            raise ObjectStorageError("Unrecognized object-storage accounting wrapper")
        unmetered = copy.copy(under_scope)
        unmetered._inner = under_scope.inner.inner
        return TenantScopedBackend(unmetered)
    if isinstance(under_scope, MeteredStorageBackend):
        return TenantScopedBackend(under_scope.inner)
    raise ObjectStorageError("Unrecognized object-storage accounting wrapper")


def migrate_legacy_object_list(
    objects: list[LegacyTenantObject],
    *,
    backend: ObjectStorageBackend,
    apply: bool,
    max_details: int = 100,
    concurrency: int = 1,
) -> dict[str, Any]:
    """Copy readable flat blobs into their owners' scoped namespaces.

    Reads through the layer directly under :class:`TenantScopedBackend` so
    encrypted legacy objects are decrypted with their original key-associated
    data, then writes through the scoped backend so they are re-encrypted for
    the scoped destination. Runs without a database session: callers load the
    ownership manifest first and close their session before blob I/O.
    """

    if not isinstance(backend, TenantScopedBackend):
        raise ObjectStorageError(
            "legacy tenant migration requires object_storage_tenant_scoped=true"
        )
    source = backend.inner
    totals: Counter[str] = Counter()
    by_category: dict[str, Counter[str]] = {}
    details: list[dict[str, Any]] = []

    def migrate(item: LegacyTenantObject) -> tuple[str, str | None]:
        # Each call enters its owner's scope on its own worker thread.
        return _migrate_one(source=source, destination=backend, item=item, apply=apply)

    if concurrency < 1:
        raise ValueError("concurrency must be at least 1")
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = list(pool.map(migrate, objects))

    for item, (outcome, error) in zip(objects, results, strict=True):
        totals[outcome] += 1
        by_category.setdefault(item.category, Counter())[outcome] += 1
        if outcome != "already_scoped" and len(details) < max_details:
            details.append(_detail(item, outcome=outcome, error=error))

    reported = sum(count for outcome, count in totals.items() if outcome != "already_scoped")
    return {
        "apply": apply,
        "referenced": len(objects),
        **{outcome: totals[outcome] for outcome in OUTCOMES},
        "categories": {
            category: {
                "referenced": sum(counts.values()),
                **{outcome: counts[outcome] for outcome in OUTCOMES},
            }
            for category, counts in sorted(by_category.items())
        },
        "details": details,
        "details_truncated": max(reported - len(details), 0),
    }


def _migrate_one(
    *,
    source: ObjectStorageBackend,
    destination: TenantScopedBackend,
    item: LegacyTenantObject,
    apply: bool,
) -> tuple[str, str | None]:
    if item.rejection is not None:
        return "rejected", item.rejection
    try:
        with _owner_scope(item):
            if destination.exists(item.object_key):
                return "already_scoped", None
            if not source.exists(item.object_key):
                return "missing_both", None
            if not apply:
                return "legacy_available", None
            with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as plaintext:
                source.download_to(item.object_key, plaintext)
                plaintext.seek(0)
                destination.put(item.object_key, plaintext, content_type=item.content_type)
            if not destination.exists(item.object_key):
                raise ObjectStorageError(
                    f"tenant-scoped destination verification failed for {item.object_key!r}"
                )
            return "migrated", None
    except ObjectStorageError as exc:
        return "failed", f"{type(exc).__name__}: {exc}"


def _owner_scope(item: LegacyTenantObject) -> AbstractContextManager[None]:
    if item.tenant_id is not None:
        return tenant_scope(item.tenant_id)
    if item.project_id is None:
        raise ObjectStorageError(
            f"{item.category} object {item.object_key!r} has neither a tenant nor a project owner"
        )
    return project_storage_scope(None, item.project_id)


def _detail(item: LegacyTenantObject, *, outcome: str, error: str | None) -> dict[str, Any]:
    return {
        "category": item.category,
        "tenant_id": str(item.tenant_id) if item.tenant_id is not None else None,
        "project_id": str(item.project_id) if item.project_id is not None else None,
        "owner_id": str(item.owner_id),
        "object_key": item.object_key,
        "outcome": outcome,
        "error": error,
    }


__all__ = [
    "CATEGORY_ASSET_AVATARS",
    "CATEGORY_DATATABLES",
    "CATEGORY_FILES",
    "CATEGORY_TENANT_LOGOS",
    "CATEGORY_WORKSPACE_THUMBNAILS",
    "LEGACY_OBJECT_CATEGORIES",
    "LegacyTenantObject",
    "OUTCOMES",
    "migrate_legacy_object_list",
    "unmetered_migration_storage",
]
