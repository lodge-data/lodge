"""Secrets health + rotation tooling (M08).

Lodge wraps every operator-facing secret (connector credentials,
webhook signing secrets, audit-destination auth headers, tenant
OIDC client secrets, MFA TOTP secrets, alert channel tokens, etc.)
in Fernet ciphertext keyed off ``settings.secret_key``. Rotating
``LODGE_SECRET_KEY`` invalidates every stored ciphertext until the
operator re-encrypts each row with the new key.

This module supplies two services:

- :func:`check_health` — read-only audit. Walks every encrypted
  column and reports per-category counts of decryptable vs
  undecryptable rows under the current key. Operators run this
  before AND after a rotation to confirm zero rows were left
  behind.
- :func:`reencrypt_all` — write-side rotation. Reads each
  encrypted row, decrypts with a caller-supplied previous key
  (typically ``LODGE_PREVIOUS_SECRET_KEY``), re-encrypts with the
  current key, and updates in place. Idempotent: rows that
  already decrypt with the current key are skipped, so a partially-
  completed rotation can resume safely.

"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select as sa_select
from sqlalchemy import update
from sqlmodel import Session

from backend.core.connectors.security.crypto import (
    decrypt_credentials,
    decrypt_string,
    encrypt_credentials,
    encrypt_string,
)
from backend.models.access.mfa import MfaCredential
from backend.models.audit.destinations import AuditDestination
from backend.models.communications.alert_channels import AlertChannel
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.oauth_apps import PlatformOAuthApp
from backend.models.pipelines import ManagedPipelineExternalTriggerCredential
from backend.models.tenants.oidc_configs import TenantOidcConfig
from backend.models.tenants.secrets import TenantSecret

logger = logging.getLogger(__name__)


# Dispatch encryption by the stored payload shape.
CATEGORY_STRING = "string"
CATEGORY_CREDENTIALS = "credentials"


@dataclass(frozen=True)
class EncryptedColumn:
    """One Fernet-wrapped column on one model.

    ``label`` is the operator-facing key in the report — keep
    stable across PRs because dashboards key on it. ``model`` is
    the SQLModel class. ``column`` is the attribute carrying the
    ciphertext. ``category`` selects between string and dict
    JSON encoding. ``nullable`` is True when the column may be
    NULL/empty (skip those rows; not a health failure).
    """

    label: str
    model: type
    column: str
    category: str
    nullable: bool = False


# Registry. Adding an encrypted column to a new model is a
# one-entry append here; the health check + rotation code paths
# both consume this list. Adding a column to a model WITHOUT an
# entry here means the rotation tool silently misses it —
# documented so future PRs add the row.
ENCRYPTED_COLUMNS: tuple[EncryptedColumn, ...] = (
    EncryptedColumn(
        label="platform_oauth_apps",
        model=PlatformOAuthApp,
        column="credentials_encrypted",
        category=CATEGORY_CREDENTIALS,
    ),
    EncryptedColumn(
        label="connector_credentials",
        model=ConnectorConfig,
        column="credentials_encrypted",
        category=CATEGORY_CREDENTIALS,
    ),
    EncryptedColumn(
        label="tenant_secrets",
        model=TenantSecret,
        column="ciphertext",
        category=CATEGORY_CREDENTIALS,
    ),
    EncryptedColumn(
        label="webhook_signing_secrets",
        # Column is named ``secret`` on WebhookSubscription, not
        # ``signing_secret_encrypted`` — the field stores Fernet
        # ciphertext but the model name predates the
        # ``_encrypted`` suffix convention. Fixed in M11 alongside
        # the security-review aggregator.
        model=WebhookSubscription,
        column="secret",
        category=CATEGORY_CREDENTIALS,
    ),
    EncryptedColumn(
        label="pipeline_external_trigger_secrets",
        model=ManagedPipelineExternalTriggerCredential,
        column="secret_encrypted",
        category=CATEGORY_STRING,
    ),
    EncryptedColumn(
        label="audit_destination_auth_headers",
        model=AuditDestination,
        column="auth_header_value",
        category=CATEGORY_STRING,
        nullable=True,
    ),
    EncryptedColumn(
        label="tenant_oidc_client_secrets",
        model=TenantOidcConfig,
        column="client_secret_encrypted",
        category=CATEGORY_STRING,
    ),
    # NOTE: TenantOidcConfigRevision is intentionally NOT in this
    # registry. Its encrypted ``client_secret`` is nested inside
    # the ``snapshot`` JSONB column rather than a top-level
    # column, so the standard column-walker can't read it. The
    # rows are historical audit-trail snapshots — re-encrypting
    # them on key rotation is not load-bearing because rolling
    # back to an old revision would re-set the live
    # TenantOidcConfig from the snapshot, and that path
    # decrypts under the previous key separately. Earlier code incorrectly
    # listed this as a top-level column; the M11 module-load
    # guard caught the drift.
    EncryptedColumn(
        label="mfa_credentials",
        model=MfaCredential,
        column="secret_encrypted",
        category=CATEGORY_STRING,
    ),
    EncryptedColumn(
        label="alert_channel_tokens",
        model=AlertChannel,
        column="auth_token_encrypted",
        category=CATEGORY_CREDENTIALS,
        nullable=True,
    ),
)


# Validate the registry at import. /security M11 caught a real
# bug here — ``webhook_signing_secrets`` had referenced
# ``signing_secret_encrypted`` which doesn't exist on the
# WebhookSubscription model (the actual column is named
# ``secret``). Pre-fix, every webhook row counted as
# undecryptable on health-check and as failed on rotation; a
# rotation completed previously would have left every webhook
# secret keyed under the OLD LODGE_SECRET_KEY. This loop fails
# loudly at import time so a future drift can't recur.
for _spec in ENCRYPTED_COLUMNS:
    if not hasattr(_spec.model, _spec.column):
        raise RuntimeError(
            f"secrets_health registry: column {_spec.column!r} "
            f"not found on {_spec.model.__name__} "
            f"(label={_spec.label!r}). Update ENCRYPTED_COLUMNS to "
            "match the model's actual column name."
        )


# ---------------------------------------------------------------------------
# Health check


@dataclass(frozen=True)
class CategoryHealth:
    """Per-category breakdown of decryptable vs undecryptable rows."""

    label: str
    total: int
    decryptable: int
    undecryptable: int
    skipped_null: int

    @property
    def healthy(self) -> bool:
        return self.undecryptable == 0


@dataclass(frozen=True)
class SecretsHealthReport:
    """Top-level report: per-category breakdown plus aggregate."""

    categories: list[CategoryHealth] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(c.total for c in self.categories)

    @property
    def total_undecryptable(self) -> int:
        return sum(c.undecryptable for c in self.categories)

    @property
    def healthy(self) -> bool:
        return all(c.healthy for c in self.categories)

    def to_dict(self) -> dict[str, Any]:
        return {
            "healthy": self.healthy,
            "total_rows": self.total,
            "total_undecryptable": self.total_undecryptable,
            "categories": [
                {
                    "label": c.label,
                    "total": c.total,
                    "decryptable": c.decryptable,
                    "undecryptable": c.undecryptable,
                    "skipped_null": c.skipped_null,
                    "healthy": c.healthy,
                }
                for c in self.categories
            ],
        }


def _decrypter_for(category: str) -> Callable[[str], Any]:
    if category == CATEGORY_STRING:
        return decrypt_string
    if category == CATEGORY_CREDENTIALS:
        return decrypt_credentials
    raise ValueError(f"unknown category: {category!r}")


def _check_one(session: Session, spec: EncryptedColumn) -> CategoryHealth:
    decrypter = _decrypter_for(spec.category)
    rows: list[Any] = list(session.scalars(sa_select(spec.model)).all())
    total = 0
    decryptable = 0
    undecryptable = 0
    skipped_null = 0
    for row in rows:
        total += 1
        ciphertext = getattr(row, spec.column, None)
        if not ciphertext:
            if spec.nullable:
                skipped_null += 1
            else:
                # NOT NULL column with empty value — treat as
                # undecryptable for visibility (the model schema
                # said this should be present).
                undecryptable += 1
            continue
        try:
            decrypter(ciphertext)
            decryptable += 1
        except (InvalidToken, ValueError, json.JSONDecodeError):
            undecryptable += 1
        except Exception as exc:  # noqa: BLE001 - defensive
            # Defensive: any unexpected error is a health failure
            # (the operator wants to investigate before rotating).
            # /security M08: logger.warning with type-name only —
            # NOT logger.exception, which would dump a traceback
            # that could echo ciphertext fragments to log
            # aggregators.
            logger.warning(
                "unexpected error decrypting %s.%s row %s: %s",
                spec.label,
                spec.column,
                getattr(row, "id", "?"),
                type(exc).__name__,
            )
            undecryptable += 1
    return CategoryHealth(
        label=spec.label,
        total=total,
        decryptable=decryptable,
        undecryptable=undecryptable,
        skipped_null=skipped_null,
    )


def check_health(session: Session) -> SecretsHealthReport:
    """Walk every registered encrypted column, attempt decryption
    of each row's ciphertext under the current ``settings.secret_key``,
    and return a per-category report.

    Read-only — the function MUST NOT modify any row. Operators
    can run it any time without operational risk.
    """
    return SecretsHealthReport(categories=[_check_one(session, spec) for spec in ENCRYPTED_COLUMNS])


# ---------------------------------------------------------------------------
# Re-encryption
# ---------------------------------------------------------------------------


def fernet_for_key(secret_key: str) -> Fernet:
    """Build a Fernet instance keyed off ``secret_key``. Mirrors the
    derivation in ``backend.core.connectors.security.crypto._get_fernet`` —
    keep the SHA-256 hash + base64 encoding in lockstep so a
    rotation tool can decrypt anything the production helper
    encrypted.

    Public so tests can import it instead of copy-pasting the
    derivation. A divergence between the test copy and the
    production derivation would silently break every rotation
    test against real secret material.
    """
    key = hashlib.sha256(secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


# Internal alias kept for the existing call sites; new code should
# use the public name.
_fernet_for_key = fernet_for_key


def _decrypt_with_key_string(ciphertext: str, secret_key: str) -> str:
    return _fernet_for_key(secret_key).decrypt(ciphertext.encode()).decode()


def _decrypt_with_key_credentials(ciphertext: str, secret_key: str) -> dict:
    return json.loads(_fernet_for_key(secret_key).decrypt(ciphertext.encode()))


def _reencrypt_one(
    session: Session, spec: EncryptedColumn, previous_secret_key: str
) -> "CategoryRotationResult":
    """Per-category rotation pass. Idempotent: rows that already
    decrypt under the CURRENT key are skipped; rows that decrypt
    only under the previous key are re-wrapped.

    Failure to decrypt under EITHER key is recorded but does not
    abort the rotation — the operator still wants the rest of the
    table re-encrypted. The tail of failed rows surfaces in the
    report so the operator can hand-investigate.
    """
    is_string = spec.category == CATEGORY_STRING
    current_decrypt = decrypt_string if is_string else decrypt_credentials
    prev_decrypt = _decrypt_with_key_string if is_string else _decrypt_with_key_credentials
    current_encrypt: Callable[[Any], str] = encrypt_string if is_string else encrypt_credentials

    rows: list[Any] = list(session.scalars(sa_select(spec.model)).all())
    skipped_null = 0
    skipped_already_current = 0
    rewrapped = 0
    failed = 0
    for row in rows:
        ciphertext = getattr(row, spec.column, None)
        if not ciphertext:
            if spec.nullable:
                skipped_null += 1
            else:
                # Non-nullable column with empty value — schema
                # invariant violated. Mirror _check_one's
                # undecryptable bump so the rotation report has
                # the same observability as the health report.
                failed += 1
            continue
        try:
            current_decrypt(ciphertext)
            skipped_already_current += 1
            continue
        except Exception:
            pass
        try:
            plaintext = prev_decrypt(ciphertext, previous_secret_key)
        except Exception:
            failed += 1
            logger.warning(
                "rotation: %s row %s failed to decrypt under previous key",
                spec.label,
                getattr(row, "id", "?"),
            )
            continue
        new_ciphertext = current_encrypt(plaintext)
        # Use a parameterised UPDATE rather than mutating the loaded
        # ORM object — avoids a session-level cascade that could
        # touch unrelated columns and surface as a noisy diff in the
        # audit log.
        session.execute(
            update(spec.model)
            .where(spec.model.id == row.id)  # type: ignore[attr-defined]
            .values({spec.column: new_ciphertext})
        )
        rewrapped += 1
    session.commit()
    return CategoryRotationResult(
        label=spec.label,
        total=len(rows),
        rewrapped=rewrapped,
        skipped_already_current=skipped_already_current,
        skipped_null=skipped_null,
        failed=failed,
    )


@dataclass(frozen=True)
class CategoryRotationResult:
    label: str
    total: int
    rewrapped: int
    skipped_already_current: int
    skipped_null: int
    failed: int


@dataclass(frozen=True)
class RotationReport:
    categories: list[CategoryRotationResult] = field(default_factory=list)

    @property
    def total_rewrapped(self) -> int:
        return sum(c.rewrapped for c in self.categories)

    @property
    def total_failed(self) -> int:
        return sum(c.failed for c in self.categories)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_rewrapped": self.total_rewrapped,
            "total_failed": self.total_failed,
            "categories": [
                {
                    "label": c.label,
                    "total": c.total,
                    "rewrapped": c.rewrapped,
                    "skipped_already_current": c.skipped_already_current,
                    "skipped_null": c.skipped_null,
                    "failed": c.failed,
                }
                for c in self.categories
            ],
        }


def reencrypt_all(session: Session, *, previous_secret_key: str) -> RotationReport:
    """Re-encrypt every registered encrypted column with the current
    ``settings.secret_key``.

    ``previous_secret_key`` MUST be the value the rows were last
    encrypted under. Idempotent: rows that already decrypt with
    the current key are skipped, so re-running after a partial
    rotation completes the remaining rows without breaking the
    successfully-rotated ones.

    Caller owns auth + audit emission; this function commits per
    category so a mid-rotation failure leaves the durable rows
    rotated rather than rolling back the entire table.
    """
    if not previous_secret_key:
        raise ValueError("previous_secret_key must be non-empty")
    # /security M08: refuse no-op rotation. If the operator forgets
    # to actually update LODGE_SECRET_KEY (or sets PREVIOUS to the
    # new value by mistake), every row hits the "current key works"
    # branch, the report says total_rewrapped=0, and the audit row
    # records outcome=success — operator believes the rotation
    # completed while the ciphertext is unchanged. Refuse loudly
    # so the misconfiguration surfaces.
    from backend.config import settings

    if previous_secret_key == settings.secret_key:
        raise ValueError(
            "previous_secret_key must differ from the current "
            "LODGE_SECRET_KEY — a same-key rotation is a no-op"
        )
    return RotationReport(
        categories=[
            _reencrypt_one(session, spec, previous_secret_key) for spec in ENCRYPTED_COLUMNS
        ]
    )


__all__ = [
    "CATEGORY_CREDENTIALS",
    "CATEGORY_STRING",
    "ENCRYPTED_COLUMNS",
    "CategoryHealth",
    "CategoryRotationResult",
    "EncryptedColumn",
    "RotationReport",
    "SecretsHealthReport",
    "check_health",
    "reencrypt_all",
]
