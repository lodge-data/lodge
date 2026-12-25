"""Per-tenant OIDC service package facade."""

from .cache import (
    _invalidate_by_config_id,
    get_tenant_oauth,
    invalidate_tenant_oauth_cache,
)
from .crud import delete_config, get_config, patch_config, upsert_config
from .errors import RevisionDecryptError, RevisionNotFoundError
from .events import (
    _EVENT_SAFE_FIELDS,
    _SNAPSHOT_FIELDS,
    _diff_event_payload,
    _emit_event,
    _record_revision,
    _snapshot_of,
)
from .revisions import get_revision, list_revisions, rollback_to_revision
from .secrets import decrypt_client_secret, encrypt_client_secret

__all__ = [
    "RevisionDecryptError",
    "RevisionNotFoundError",
    "_EVENT_SAFE_FIELDS",
    "_SNAPSHOT_FIELDS",
    "_diff_event_payload",
    "_emit_event",
    "_invalidate_by_config_id",
    "_record_revision",
    "_snapshot_of",
    "decrypt_client_secret",
    "delete_config",
    "encrypt_client_secret",
    "get_config",
    "get_revision",
    "get_tenant_oauth",
    "invalidate_tenant_oauth_cache",
    "list_revisions",
    "patch_config",
    "rollback_to_revision",
    "upsert_config",
]
