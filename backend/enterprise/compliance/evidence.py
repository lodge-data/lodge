"""SOC2-ready compliance evidence aggregator.

Single-call aggregator an auditor's toolchain can poll to
collect current-state evidence of implemented controls across
the deployment. Returns structured JSON describing:

- **Audit chain integrity** — row count + verification outcome
  from the audit hash chain.
- **Retention policies** — enabled count + last-applied
  timestamps from the retention engine.
- **Encryption** — whether object-storage encryption is wired.
- **Authentication** — OIDC / MFA / API-key posture.
- **Observability** — OpenTelemetry / metrics / Sentry state.
- **Scheduled controls** — which audit-critical periodic tasks
  are enabled (retention, hash verify, etc.).

Every field is **configured-state-only**, not effectiveness
evidence. A downstream audit's "this control actually
prevented X" requires correlating audit events to outcomes,
which is substantial work and out of scope here. This module
ships the observable controls-implemented surface that SOC2 CC
auditors ask for at the start of every engagement.

**Privacy posture:** all counters are aggregate; no row-level
content, no user identifiers, no project names. The only
reason to gate it as admin-only is to avoid an unauthenticated
attacker fingerprinting the deployment before finding a real
vulnerability — the data itself is not sensitive.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session, select

from backend.config import settings
from backend.models.audit.logs import AuditLog
from backend.models.operations.retention_policies import RetentionPolicy

logger = logging.getLogger(__name__)


def iso_utc(dt: Optional[datetime]) -> Optional[str]:
    """Serialize a datetime as ISO-8601 UTC, returning ``None`` for
    ``None`` input. Naive datetimes (which Postgres should never
    return but SQLite tests sometimes do) are coerced to UTC.

    Lifted out of ``ComplianceEvidence.to_dict`` so the controls
    rollup can reuse the exact same serialization without copying
    the helper — auditor tooling parses both endpoint payloads and
    a divergence in the timestamp format would silently break it.
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class AuditChainEvidence:
    """Hash-chain integrity snapshot.

    ``status`` distinguishes four outcomes that a plain
    ``verified: bool`` would conflate:

    - ``"verified"`` — every row's hash checked out AND the chain
      head matches the watermark.
    - ``"tampered"`` — a row's ``prev_hash`` or ``row_hash``
      didn't match the recomputation. ``first_tamper_id`` points
      at the offending row.
    - ``"truncated"`` — the chain walked cleanly but the
      watermark says there should be more rows or a different
      head, indicating tail deletion. The chain alone can't
      detect this.
    - ``"error"`` — the verifier itself crashed (server logs
      have the stack trace). An auditor sees "error" and knows
      the answer is *unknown*, not confirmed-tampered.

    ``verified`` remains as a convenience boolean for quick
    dashboard reads — True iff ``status == "verified"``.
    """

    status: str  # "verified" | "tampered" | "truncated" | "error"
    total_rows: int
    verified: bool
    verified_rows: int
    first_tamper_id: Optional[str]
    first_tamper_reason: Optional[str]


@dataclass(frozen=True)
class RetentionEvidence:
    """Retention posture: how many policies exist, how many are
    enabled, and whether the scheduled task that applies them
    is on."""

    policy_count: int
    enabled_count: int
    scheduled_task_enabled: bool
    # Most recent ``last_applied_at`` across enabled policies —
    # signals "retention has run recently" vs "policies exist
    # but the scheduler never ran."
    last_applied_at: Optional[datetime]


@dataclass(frozen=True)
class EncryptionEvidence:
    """Object-storage encryption config.

    Named ``object_storage`` (not ``encryption``) in the JSON
    response because this is **one layer only** — the
    deployment also has Postgres-at-rest (operator's
    responsibility, not programmatically detectable from the
    app), Fernet-wrapped webhook secrets and
    service-account secrets, and TLS-in-transit
    via nginx. Reporting "encryption: true" from a single
    field would overstate coverage to an auditor.

    ``webhook_secrets_encrypted`` is ALWAYS True — webhook
    secrets are Fernet-wrapped at the model layer
    (``WebhookSubscription.secret``) regardless of deployment
    config. Reported for completeness so auditors have
    affirmative evidence of that control.

    ``api_key_hashing`` is ALWAYS True for the same reason —
    API keys are SHA-256 hashed at issue time;
    plaintext is returned exactly once.
    """

    object_storage_encrypted: bool
    webhook_secrets_encrypted: bool = True
    api_key_hashing: bool = True


@dataclass(frozen=True)
class AuthEvidence:
    """Authentication posture: feature availability + *usage*
    signals. Feature flags alone don't tell an auditor
    whether controls are in use; pairing each available
    feature with an active-count distinguishes "wired" from
    "wired and adopted."
    """

    oidc_enabled: bool
    saml_enabled: bool
    scim_enabled: bool
    # Count of non-revoked API keys. Zero means the
    # feature is available but no operators have issued keys.
    api_key_active_count: int
    # Count of non-deactivated service-account identities.
    service_account_count: int


@dataclass(frozen=True)
class ObservabilityEvidence:
    """Observability features state."""

    metrics_enabled: bool
    sentry_configured: bool
    otel_enabled: bool


@dataclass(frozen=True)
class ComplianceEvidence:
    """The full evidence envelope. ``collected_at`` is included
    so an auditor's toolchain can detect stale reports."""

    collected_at: datetime
    audit_chain: AuditChainEvidence
    retention: RetentionEvidence
    encryption: EncryptionEvidence
    auth: AuthEvidence
    observability: ObservabilityEvidence

    def to_dict(self) -> dict[str, Any]:
        """Serialize for JSON response. Datetimes → ISO-8601 UTC."""
        return {
            "collected_at": iso_utc(self.collected_at),
            "audit_chain": {
                "status": self.audit_chain.status,
                "total_rows": self.audit_chain.total_rows,
                "verified": self.audit_chain.verified,
                "verified_rows": self.audit_chain.verified_rows,
                "first_tamper_id": self.audit_chain.first_tamper_id,
                "first_tamper_reason": self.audit_chain.first_tamper_reason,
            },
            "retention": {
                "policy_count": self.retention.policy_count,
                "enabled_count": self.retention.enabled_count,
                "scheduled_task_enabled": self.retention.scheduled_task_enabled,
                "last_applied_at": iso_utc(self.retention.last_applied_at),
            },
            # Intentionally named ``object_storage`` (not
            # ``encryption``) — this is one layer only; the
            # deployment also has Postgres-at-rest, Fernet-
            # wrapped secrets, and TLS-in-transit. A key
            # called ``encryption`` would overstate coverage.
            "object_storage": {
                "encrypted": self.encryption.object_storage_encrypted,
            },
            "secrets": {
                "webhook_secrets_encrypted": self.encryption.webhook_secrets_encrypted,
                "api_key_hashing": self.encryption.api_key_hashing,
            },
            "auth": {
                "oidc_enabled": self.auth.oidc_enabled,
                "saml_enabled": self.auth.saml_enabled,
                "scim_enabled": self.auth.scim_enabled,
                "api_key_active_count": self.auth.api_key_active_count,
                "service_account_count": self.auth.service_account_count,
            },
            "observability": {
                "metrics_enabled": self.observability.metrics_enabled,
                "sentry_configured": self.observability.sentry_configured,
                "otel_enabled": self.observability.otel_enabled,
            },
        }


def _collect_audit_chain(session: Session) -> AuditChainEvidence:
    """Run the chain verifier. Never raises — auditor tooling
    polling every N minutes shouldn't crash an api worker if
    the chain is somehow broken or the table is missing."""
    try:
        from backend.core.ops.audit_chain import verify_chain

        result = verify_chain(session)
    except Exception:
        logger.exception("soc2 evidence: audit chain verify failed")
        return AuditChainEvidence(
            status="error",
            total_rows=0,
            verified=False,
            verified_rows=0,
            first_tamper_id=None,
            first_tamper_reason="verify_chain raised (see server logs)",
        )
    return AuditChainEvidence(
        # Use the verifier's status field directly — it now
        # distinguishes "tampered" (in-chain hash mismatch) from
        # "truncated" (chain valid but watermark says rows are
        # missing). Collapsing both to "tampered" would hide the
        # exact failure mode from the auditor.
        status=result.status,
        total_rows=result.total_rows,
        verified=result.ok,
        verified_rows=result.verified_rows,
        first_tamper_id=(str(result.first_tamper_id) if result.first_tamper_id else None),
        first_tamper_reason=result.first_tamper_reason,
    )


def _collect_retention(session: Session) -> RetentionEvidence:
    from sqlalchemy import func

    policies = list(session.scalars(select(RetentionPolicy)).all())
    policy_count = len(policies)
    enabled_count = sum(1 for p in policies if p.enabled)
    last_applied_at: Optional[datetime] = None
    if enabled_count:
        stmt = select(func.max(RetentionPolicy.last_applied_at)).where(
            RetentionPolicy.enabled.is_(True)
        )
        last_applied_at = session.execute(stmt).scalar()
    return RetentionEvidence(
        policy_count=policy_count,
        enabled_count=enabled_count,
        scheduled_task_enabled=settings.scheduled_retention_policies_enabled,
        last_applied_at=last_applied_at,
    )


def _collect_encryption() -> EncryptionEvidence:
    # The factory wraps with ``EncryptingBackend`` iff the key
    # is non-empty; reading the setting is the authoritative
    # check without needing to construct a backend instance
    # (which might fail for unrelated reasons like missing
    # boto3).
    key = (settings.object_storage_encryption_key or "").strip()
    return EncryptionEvidence(object_storage_encrypted=bool(key))


def _collect_auth(session: Session) -> AuthEvidence:
    # Auth evidence is usage-based, not availability-based:
    # feature flags alone don't tell an auditor whether the
    # control is in use. Count active (non-revoked) API keys
    # + active service accounts.
    from sqlalchemy import func

    from backend.models.access.api_keys import ApiKey
    from backend.models.access.service_accounts import ServiceAccount

    sa_count_stmt = (
        select(func.count())
        .select_from(ServiceAccount)
        .where(ServiceAccount.deactivated_at.is_(None))
    )
    sa_count = int(session.execute(sa_count_stmt).scalar() or 0)
    ak_count_stmt = select(func.count()).select_from(ApiKey).where(ApiKey.revoked_at.is_(None))
    ak_count = int(session.execute(ak_count_stmt).scalar() or 0)
    return AuthEvidence(
        oidc_enabled=settings.oidc_enabled,
        saml_enabled=settings.saml_enabled,
        scim_enabled=bool((settings.scim_auth_token or "").strip()),
        api_key_active_count=ak_count,
        service_account_count=sa_count,
    )


def _collect_observability() -> ObservabilityEvidence:
    return ObservabilityEvidence(
        metrics_enabled=settings.metrics_enabled,
        sentry_configured=bool(settings.sentry_dsn),
        otel_enabled=settings.otel_enabled,
    )


def collect_evidence(session: Session) -> ComplianceEvidence:
    """Assemble the full evidence envelope. Caller owns auth +
    session lifecycle; this function is read-only."""
    return ComplianceEvidence(
        collected_at=datetime.now(timezone.utc),
        audit_chain=_collect_audit_chain(session),
        retention=_collect_retention(session),
        encryption=_collect_encryption(),
        auth=_collect_auth(session),
        observability=_collect_observability(),
    )


def _audit_entry_count_by_type(
    session: Session, *, since: Optional[datetime] = None
) -> dict[str, int]:
    """Return a per-event-type count of audit_log rows. Used by
    markdown evidence renderers (future) to show distribution
    of admin actions. ``since`` optional — when set, only
    counts rows emitted after that timestamp.

    Not surfaced in the JSON response yet (too wide a surface
    for a single-call auditor poll); extracted here so the
    markdown renderer can use it without a second endpoint.
    """
    from sqlalchemy import func

    stmt = select(AuditLog.event_type, func.count()).group_by(AuditLog.event_type)
    if since is not None:
        stmt = stmt.where(AuditLog.created_at >= since)
    rows = session.execute(stmt).all()
    return {event_type: int(count) for event_type, count in rows}
