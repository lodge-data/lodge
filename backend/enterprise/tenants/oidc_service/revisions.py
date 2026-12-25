"""Revision history and rollback for tenant OIDC configuration."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session, col, desc, select

from backend.models.tenants.oidc_config_revisions import TenantOidcConfigRevision
from backend.models.tenants.oidc_configs import TenantOidcConfig

from .cache import _invalidate_by_config_id
from .crud import get_config
from .errors import RevisionDecryptError, RevisionNotFoundError
from .events import _diff_event_payload, _emit_event, _record_revision, _snapshot_of
from .secrets import decrypt_client_secret


def list_revisions(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    limit: int = 50,
) -> list[TenantOidcConfigRevision]:
    return list(
        session.scalars(
            select(TenantOidcConfigRevision)
            .where(col(TenantOidcConfigRevision.tenant_id) == tenant_id)
            .order_by(desc(col(TenantOidcConfigRevision.created_at)))
            .limit(limit)
        )
    )


def get_revision(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Optional[TenantOidcConfigRevision]:
    return session.scalar(
        select(TenantOidcConfigRevision).where(
            col(TenantOidcConfigRevision.id) == revision_id,
            col(TenantOidcConfigRevision.tenant_id) == tenant_id,
        )
    )


def rollback_to_revision(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    revision_id: uuid.UUID,
    actor_id: Optional[uuid.UUID] = None,
) -> Optional[TenantOidcConfig]:
    """Restore the config to the snapshot captured by ``revision_id``."""
    revision = get_revision(session, tenant_id=tenant_id, revision_id=revision_id)
    if revision is None:
        raise RevisionNotFoundError(f"Revision {revision_id} not found for tenant {tenant_id}.")

    snapshot = revision.snapshot
    if snapshot is not None:
        ciphertext = snapshot.get("client_secret_encrypted")
        if ciphertext:
            try:
                decrypt_client_secret(ciphertext)
            except Exception as cipher_exc:
                raise RevisionDecryptError(
                    "The stored client_secret ciphertext from this revision is "
                    "no longer readable with the current connector key. "
                    "Re-enter the secret manually rather than rolling back."
                ) from cipher_exc

    existing = get_config(session, tenant_id=tenant_id)
    pre_rollback_snapshot = _snapshot_of(existing)

    if snapshot is None:
        config_id_for_revision = existing.id if existing is not None else uuid.uuid4()
        if existing is not None:
            old_id = existing.id
            session.delete(existing)
            session.flush()
        rollback_revision = _record_revision(
            session,
            tenant_id=tenant_id,
            config_id=config_id_for_revision,
            verb="rollback",
            snapshot=pre_rollback_snapshot,
            actor_id=actor_id,
        )
        _emit_event(
            session,
            verb="rolled_back",
            tenant_id=tenant_id,
            payload={
                **_diff_event_payload(
                    before=pre_rollback_snapshot,
                    after=None,
                    revision_id=rollback_revision.id,
                ),
                "to_revision_id": str(revision_id),
            },
            actor_id=actor_id,
        )
        session.commit()
        if existing is not None:
            _invalidate_by_config_id(old_id)
        return None

    if existing is None:
        existing = TenantOidcConfig(id=uuid.uuid4(), tenant_id=tenant_id, **snapshot)
        session.add(existing)
    else:
        for field, value in snapshot.items():
            setattr(existing, field, value)
        session.add(existing)
    session.flush()
    after = _snapshot_of(existing)
    rollback_revision = _record_revision(
        session,
        tenant_id=tenant_id,
        config_id=existing.id,
        verb="rollback",
        snapshot=pre_rollback_snapshot,
        actor_id=actor_id,
    )
    _emit_event(
        session,
        verb="rolled_back",
        tenant_id=tenant_id,
        payload={
            **_diff_event_payload(
                before=pre_rollback_snapshot,
                after=after,
                revision_id=rollback_revision.id,
            ),
            "to_revision_id": str(revision_id),
        },
        actor_id=actor_id,
    )
    session.commit()
    session.refresh(existing)
    _invalidate_by_config_id(existing.id)
    return existing
