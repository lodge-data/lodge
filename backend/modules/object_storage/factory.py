"""Object-storage backend factory.

Reads :class:`Settings` and returns the configured backend. Kept
separate from the backends themselves so the module import graph
doesn't pull ``boto3`` on a local-FS deployment.
"""

from __future__ import annotations

import logging
from typing import Optional

from backend.config import Settings
from backend.config import settings as _default_settings
from backend.modules.object_storage.azure import AzureBlobBackend
from backend.modules.object_storage.base import ObjectStorageBackend, ObjectStorageError
from backend.modules.object_storage.cipher import ChunkedAesGcmCipher, FernetCipher
from backend.modules.object_storage.encrypted import EncryptingBackend
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.metering import MeteredStorageBackend
from backend.modules.object_storage.quota import ResourceStorageQuotaBackend
from backend.modules.object_storage.s3 import S3Backend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

logger = logging.getLogger(__name__)
_UNENCRYPTED_WARNING_KEYS: set[tuple[str, str, bool]] = set()


class UnknownBackendError(ObjectStorageError):
    """Raised when ``object_storage_backend`` names a backend that
    isn't implemented. Caught at app startup so operators get an
    immediate actionable error rather than a runtime failure on
    first request."""


def _backend_config_key(cfg: Settings) -> tuple:
    """Every settings field the factory reads, as a hashable identity.

    Keying the cache on configuration CONTENT (not on object identity or a
    boolean) means a mutated process-global settings object — tests, or the
    lifespan settings-override load — naturally builds a fresh backend
    instead of serving a stale one.
    """
    return (
        cfg.object_storage_backend,
        cfg.object_storage_signing_key,
        cfg.secret_key,
        str(cfg.object_storage_local_root or ""),
        str(cfg.storage_root),
        cfg.object_storage_s3_bucket,
        cfg.object_storage_s3_region,
        cfg.object_storage_s3_endpoint_url,
        cfg.object_storage_s3_access_key_id,
        cfg.object_storage_s3_secret_access_key,
        cfg.object_storage_azure_account_url,
        cfg.object_storage_azure_container,
        cfg.object_storage_azure_connection_string,
        cfg.default_max_storage_gb,
        cfg.object_storage_encryption_key,
        bool(cfg.object_storage_tenant_scoped),
    )


# One entry is the norm (a process has one blob config); the small bound
# only guards tests that cycle ad-hoc Settings instances.
_BACKEND_CACHE: dict[tuple, ObjectStorageBackend] = {}
_BACKEND_CACHE_MAX_ENTRIES = 4


def object_signing_secret(settings: Optional[Settings] = None) -> str:
    """The key every signed object capability is derived from.

    Falls back to ``secret_key`` so out-of-the-box deployments get signed URLs
    without extra env wiring; both secrets are server-held. Operators who
    rotate JWT keys independently set ``object_storage_signing_key`` to
    decouple the two. Empty means signing is not configured.
    """
    cfg = settings or _default_settings
    return cfg.object_storage_signing_key or cfg.secret_key


def reset_object_storage_cache_for_tests() -> None:
    """Drop memoized backends. Test-only; never called in production."""
    _BACKEND_CACHE.clear()


def get_object_storage(settings: Optional[Settings] = None) -> ObjectStorageBackend:
    """Return the concrete backend configured in settings.

    ``settings`` is optional so tests can pass an ad-hoc
    ``Settings`` instance without mutating the process-global
    cached one. Production callers leave it unset and get the
    shared cached settings.

    The built backend is memoized per configuration: SDK clients carry
    credential token caches and pooled TLS connections, and rebuilding
    them per call made every blob read pay a fresh credential probe +
    handshake (measured as the dominant constant in avatar latency).
    Every wrapper in the stack is stateless/thread-safe, so one shared
    instance per configuration is sound.

    When ``object_storage_encryption_key`` is set the backend is
    wrapped in :class:`EncryptingBackend` so all reads/writes
    use chunked AES-256-GCM; legacy Fernet blobs remain readable.
    A wrong / missing key
    causes :meth:`health_check` to fail loudly rather than
    silently corrupting objects.
    """
    cfg = settings or _default_settings
    cache_key = _backend_config_key(cfg)
    cached = _BACKEND_CACHE.get(cache_key)
    if cached is not None:
        return cached
    backend = cfg.object_storage_backend
    if backend == "local":
        signing = object_signing_secret(cfg) or None
        inner: ObjectStorageBackend = LocalFilesystemBackend(
            cfg.object_storage_local_root or cfg.storage_root,
            signing_secret=signing,
        )
    elif backend == "s3":
        inner = S3Backend(
            bucket=cfg.object_storage_s3_bucket,
            region=cfg.object_storage_s3_region or None,
            endpoint_url=cfg.object_storage_s3_endpoint_url or None,
            access_key_id=cfg.object_storage_s3_access_key_id or None,
            secret_access_key=cfg.object_storage_s3_secret_access_key or None,
        )
    elif backend == "azure":
        inner = AzureBlobBackend(
            account_url=cfg.object_storage_azure_account_url or None,
            container=cfg.object_storage_azure_container,
            connection_string=cfg.object_storage_azure_connection_string or None,
        )
    else:
        raise UnknownBackendError(
            f"Unknown object_storage_backend {backend!r}; expected 'local', 's3', or 'azure'"
        )

    inner = ResourceStorageQuotaBackend(
        inner,
        tenant_scoped=cfg.object_storage_tenant_scoped,
        deployment_max_bytes=cfg.default_max_storage_gb * 1024**3
        if cfg.default_max_storage_gb is not None
        else None,
    )

    inner = MeteredStorageBackend(
        inner,
        signing_secret=object_signing_secret(cfg),
        tenant_scoped=cfg.object_storage_tenant_scoped,
    )

    if cfg.object_storage_encryption_key:
        legacy_cipher = FernetCipher(cfg.object_storage_encryption_key)
        cipher = ChunkedAesGcmCipher(
            cfg.object_storage_encryption_key,
            legacy_cipher=legacy_cipher,
        )
        inner = EncryptingBackend(inner, cipher)
    else:
        # Surface a startup-time signal when blob persistence runs
        # unencrypted. The factory returns the unencrypted backend;
        # that's a valid choice for non-PHI deployments. But operators
        # handling regulated (HIPAA / IRB / FERPA / export-controls)
        # content need to KNOW whether their blob store is encrypted
        # at rest, and a silent-no-warning factory hides the choice.
        # WARNING level so it shows in the standard log stream without
        # polluting INFO traffic.
        warning_key = (
            backend,
            (
                cfg.object_storage_s3_bucket
                if backend == "s3"
                else cfg.object_storage_azure_container
                if backend == "azure"
                else str(cfg.object_storage_local_root or cfg.storage_root)
            ),
            bool(cfg.object_storage_tenant_scoped),
        )
        if warning_key not in _UNENCRYPTED_WARNING_KEYS:
            _UNENCRYPTED_WARNING_KEYS.add(warning_key)
            logger.warning(
                "Object storage configured without object_storage_encryption_key. "
                "Original document bytes (potentially PHI / IRB / export-controlled) "
                "will not have Lodge application-layer encryption. Set "
                "LODGE_OBJECT_STORAGE_ENCRYPTION_KEY to a 32-byte base64url key or rely on "
                "and verify storage-provider encryption at rest."
            )

    # Tenant-scoping is OUTERMOST so the inner ciphertext blobs
    # land at tenant-prefixed keys. Off by default so legacy
    # single-tenant deployments stay flat. Operators flip this on
    # alongside a per-tenant migration of existing keys (handled
    # by separate tooling).
    if cfg.object_storage_tenant_scoped:
        inner = TenantScopedBackend(inner)
    if len(_BACKEND_CACHE) >= _BACKEND_CACHE_MAX_ENTRIES:
        _BACKEND_CACHE.clear()
    _BACKEND_CACHE[cache_key] = inner
    return inner
