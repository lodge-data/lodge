"""Pluggable object storage for large assets.

Document blobs, datatable parquet archives, and backup bundles
live off Postgres on an object store abstracted behind
:class:`ObjectStorageBackend`. The abstraction is independent of
any specific cloud provider so additional backends can be added
without touching callers.

Bundled backends are local filesystem, Amazon S3-compatible storage,
and Azure Blob Storage. Cloud SDKs are loaded only when their backend
is selected. Operators pick the backend via
``settings.object_storage_backend``.

Keys: forward-slash-separated logical paths (``"documents/abc/
body.pdf"``). Never absolute, never with ``..`` segments — the
key validator enforces this at the write boundary so a local-FS
backend can't be used to traverse outside its root and a cloud
backend can't accept keys that would confuse URL encoders.
"""

from backend.modules.object_storage.azure import (
    AzureBlobBackend,
    AzureBlobBackendUnavailableError,
)
from backend.modules.object_storage.base import (
    InvalidObjectKeyError,
    ObjectNotFoundError,
    ObjectStorageBackend,
    ObjectStorageError,
    ObjectStorageHealth,
    StorageUsage,
    StoredObject,
    validate_object_key,
)
from backend.modules.object_storage.cipher import (
    ChunkedAesGcmCipher,
    Cipher,
    CipherError,
    CipherUnavailableError,
    DecryptionError,
    FernetCipher,
)
from backend.modules.object_storage.encrypted import EncryptingBackend
from backend.modules.object_storage.factory import (
    UnknownBackendError,
    get_object_storage,
)
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.quota import (
    ResourceStorageQuotaBackend,
    StorageQuotaBackend,
    StorageQuotaExceededError,
)
from backend.modules.object_storage.s3 import S3Backend, S3BackendUnavailableError
from backend.modules.object_storage.tenant_scoped import project_storage_scope

__all__ = [
    "Cipher",
    "ChunkedAesGcmCipher",
    "CipherError",
    "CipherUnavailableError",
    "DecryptionError",
    "EncryptingBackend",
    "FernetCipher",
    "InvalidObjectKeyError",
    "AzureBlobBackend",
    "AzureBlobBackendUnavailableError",
    "LocalFilesystemBackend",
    "ObjectNotFoundError",
    "ObjectStorageBackend",
    "ObjectStorageError",
    "ObjectStorageHealth",
    "S3Backend",
    "S3BackendUnavailableError",
    "StorageQuotaBackend",
    "StorageQuotaExceededError",
    "ResourceStorageQuotaBackend",
    "StorageUsage",
    "StoredObject",
    "UnknownBackendError",
    "get_object_storage",
    "project_storage_scope",
    "validate_object_key",
]
