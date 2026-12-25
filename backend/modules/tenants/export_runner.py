"""Encrypted tenant export runner.

Builds the per-tenant ZIP via the existing
``export_tenant_data`` helper, encrypts it with the operator-
configured Fernet key, writes the result through the configured
object_storage backend, and records a row in ``tenant_exports``
for the admin UI to list + download later.

Why encrypt at the export layer rather than at the storage
layer:

The ``EncryptingBackend`` wraps every storage put/get with
Fernet, but tenant exports are different — operators take exports
off-host and decrypt them client-side. The encryption has to
happen *before* the bytes leave Lodge's process so the resulting
file is independent of which storage backend Lodge is configured
with. An operator who flips ``LODGE_OBJECT_STORAGE_BACKEND`` from
local to s3 next week shouldn't suddenly find old exports
unreadable.

Hard rule: when ``LODGE_TENANT_EXPORT_ENCRYPTION_KEY`` is empty,
``run_export`` raises. Lodge will never write a tenant export to
shared storage in plaintext — that's a multi-tenant data leak
hazard, not an operator preference.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from sqlmodel import Session, select

from backend.config import Settings
from backend.config import settings as _default_settings
from backend.models.tenants.exports import (
    SOURCE_MANUAL,
    SOURCE_SCHEDULED,
    STATUS_FAILURE,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    TenantExport,
)
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.tenants.lifecycle import (
    build_tenant_zip_bytes,
    export_tenant_data,
)

logger = logging.getLogger(__name__)


class TenantExportError(Exception):
    """Raised when a precondition for the export runner isn't met
    (missing encryption key, invalid key shape). Distinct from
    runtime failures during the export itself, which are recorded
    on the ``TenantExport`` row instead of raised."""


# Sentinel suffix used in the storage key so it's obvious the
# bytes on disk are encrypted, not raw ZIP. Operators ``ls``-ing
# the bucket see the suffix and don't try to ``unzip`` directly.
_STORAGE_SUFFIX = ".zip.fernet"


@dataclass(frozen=True)
class ExportArtifact:
    """Output of a successful export run."""

    storage_key: str
    size_bytes: int
    encryption_key_fingerprint: str


def _key_fingerprint(fernet_key: str) -> str:
    """Short fingerprint for the audit row. First 8 bytes of
    sha256(key) base64-encoded — enough to distinguish keys
    without storing the secret itself."""
    digest = hashlib.sha256(fernet_key.encode("utf-8")).digest()[:8]
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _resolve_fernet(settings: Settings) -> Fernet:
    key = settings.tenant_export_encryption_key
    if not key:
        raise TenantExportError(
            "LODGE_TENANT_EXPORT_ENCRYPTION_KEY is empty. Tenant exports "
            "must be encrypted at rest; refusing to run unencrypted. "
            "Generate a key via "
            '`python -c "from cryptography.fernet import Fernet; '
            'print(Fernet.generate_key().decode())"`'
        )
    try:
        return Fernet(key.encode("utf-8") if isinstance(key, str) else key)
    except (ValueError, InvalidToken) as exc:
        raise TenantExportError(
            "LODGE_TENANT_EXPORT_ENCRYPTION_KEY is malformed. Fernet "
            "keys are 32-byte URL-safe base64 strings."
        ) from exc


def _storage_key(prefix: str, tenant_id: uuid.UUID, started_at: datetime) -> str:
    """Build the object-storage key for an export. The shape is
    ``{prefix}/{tenant_id}/{YYYYMMDD-HHMMSS}.zip.fernet`` so
    operators listing the bucket can find every export for a
    tenant by listing one prefix and the chronological ordering
    is filesystem-natural."""
    stamp = started_at.strftime("%Y%m%d-%H%M%S")
    return f"{prefix.rstrip('/')}/{tenant_id}/{stamp}{_STORAGE_SUFFIX}"


def run_export(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    actor_user_id: Optional[uuid.UUID],
    source: str,
    settings: Optional[Settings] = None,
) -> TenantExport:
    """Build, encrypt, store, and record a tenant export.

    Always returns the row (success or failure). The row is
    durable from the moment ``run_export`` is called so a crashed
    runner leaves an observable ``status='running'`` row that the
    admin UI can surface for cleanup.

    Raises ``TenantExportError`` only on configuration problems
    detected before any write — encryption key missing or
    malformed. Per-export runtime failures (object storage
    rejected the put, ZIP build raised on a corrupt row) are
    recorded as ``status='failure'`` with truncated error text.
    """
    if source not in (SOURCE_MANUAL, SOURCE_SCHEDULED):
        raise TenantExportError(f"invalid source {source!r}")
    cfg = settings or _default_settings
    fernet = _resolve_fernet(cfg)
    fingerprint = _key_fingerprint(cfg.tenant_export_encryption_key)

    started = datetime.now(timezone.utc)
    row = TenantExport(
        tenant_id=tenant_id,
        started_at=started,
        status=STATUS_RUNNING,
        actor_user_id=actor_user_id,
        source=source,
        encryption_key_fingerprint=fingerprint,
    )
    session.add(row)
    session.commit()
    session.refresh(row)

    try:
        bundle = export_tenant_data(session, tenant_id)
        zip_bytes = build_tenant_zip_bytes(bundle)
        encrypted = fernet.encrypt(zip_bytes)
        storage_key = _storage_key(cfg.tenant_export_storage_prefix, tenant_id, started)
        backend = get_object_storage(cfg)
        backend.put(
            storage_key,
            encrypted,
            content_type="application/octet-stream",
        )
    except Exception as exc:  # noqa: BLE001 — runner records every failure
        logger.exception("tenant export %s failed", row.id)
        # A failed statement (including a scheduler statement timeout) leaves
        # the transaction aborted; without this the failure row below could
        # not commit and the export would stay 'running' forever.
        session.rollback()
        row.status = STATUS_FAILURE
        row.finished_at = datetime.now(timezone.utc)
        # Type name only — SDK error strings (boto3 ClientError,
        # SQLAlchemy IntegrityError) can carry connection URIs,
        # bucket ARNs, and presigned-URL fragments. Operators
        # diagnose detail from logger.exception above; the
        # durable row stays clean. Same posture as the encrypting
        # storage backend and the related export paths.
        row.error_text = type(exc).__name__
        session.add(row)
        session.commit()
        session.refresh(row)
        return row

    row.status = STATUS_SUCCESS
    row.finished_at = datetime.now(timezone.utc)
    row.storage_key = storage_key
    row.size_bytes = len(encrypted)
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def read_export_bytes(
    export: TenantExport,
    *,
    settings: Optional[Settings] = None,
) -> bytes:
    """Stream an export's encrypted bytes back from object storage.

    The caller is responsible for handing them to the operator —
    Lodge does NOT decrypt before serving. The operator decrypts
    client-side using the same key so a misconfigured Lodge can't
    accidentally hand out plaintext to the admin's browser.
    """
    if not export.storage_key:
        raise TenantExportError("export has no storage_key (not yet successful)")
    cfg = settings or _default_settings
    backend = get_object_storage(cfg)
    return backend.get(export.storage_key)


def apply_retention(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID] = None,
    retention_days: int,
    settings: Optional[Settings] = None,
) -> list[uuid.UUID]:
    """Hard-delete every successful export older than
    ``retention_days``. Returns the deleted row ids.

    The blob is removed first; only after a successful object-
    storage delete does the DB row go. A delete that fails on the
    blob side leaves the row + the blob in place — better to
    leave the row pointing at an orphaned blob than to lose the
    audit-trail evidence that the export ever existed.

    ``tenant_id=None`` sweeps every tenant. Per-tenant retention
    days is the common case; the global sweep is for the
    scheduler hook to walk active schedules and clean up each.
    """
    if retention_days < 1:
        raise ValueError("retention_days must be >= 1")
    cfg = settings or _default_settings
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)

    stmt = select(TenantExport).where(TenantExport.started_at < cutoff)
    if tenant_id is not None:
        stmt = stmt.where(TenantExport.tenant_id == tenant_id)

    candidates = session.scalars(stmt).all()
    backend = get_object_storage(cfg)
    deleted: list[uuid.UUID] = []
    for row in candidates:
        try:
            if row.storage_key:
                backend.delete(row.storage_key)
        except Exception:  # noqa: BLE001 — best effort
            logger.exception(
                "tenant export %s blob delete failed; preserving DB row "
                "to avoid orphaning audit trail",
                row.id,
            )
            continue
        session.delete(row)
        deleted.append(row.id)
    if deleted:
        session.commit()
    return deleted


__all__ = [
    "ExportArtifact",
    "TenantExportError",
    "apply_retention",
    "read_export_bytes",
    "run_export",
]
