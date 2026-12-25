"""Secrets health + rotation admin endpoints (M08).

Operators run these around a ``LODGE_SECRET_KEY`` rotation:

1. ``GET /admin/secrets/health`` — pre-rotation snapshot. Confirms
   every encrypted row decrypts under the current key (baseline).
2. Operator rotates ``LODGE_SECRET_KEY`` to a new value, restarts
   the service, AND sets ``LODGE_PREVIOUS_SECRET_KEY`` to the old
   value.
3. ``POST /admin/secrets/reencrypt`` — re-wraps every row with the
   new current key. Idempotent.
4. ``GET /admin/secrets/health`` — post-rotation. Confirms zero
   rows are undecryptable under the new current key.
5. Operator drops ``LODGE_PREVIOUS_SECRET_KEY`` from the env.

The endpoints are admin-gated. The reencrypt endpoint is also
gated on the env var being set — without ``LODGE_PREVIOUS_SECRET_KEY``
the request fails with 412 (Precondition Failed) so the operator
sees the missing prerequisite immediately rather than the tool
running a no-op pass.
"""

from __future__ import annotations

import logging
import os

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from backend.api.auth import require_system_admin
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.core.ops.secrets_health import (
    check_health,
    reencrypt_all,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/secrets", tags=["admin", "secrets"])


PREVIOUS_KEY_ENV = "LODGE_PREVIOUS_SECRET_KEY"


class CategoryHealthResponse(BaseModel):
    label: str
    total: int
    decryptable: int
    undecryptable: int
    skipped_null: int
    healthy: bool


class SecretsHealthResponse(BaseModel):
    healthy: bool
    total_rows: int
    total_undecryptable: int
    categories: list[CategoryHealthResponse]


@router.get("/health", response_model=SecretsHealthResponse)
def secrets_health(
    user: AuthUser = Depends(require_system_admin),
) -> SecretsHealthResponse:
    """Per-category breakdown of encrypted-row decryptability under
    the current ``LODGE_SECRET_KEY``. Read-only; safe to poll on a
    health-check cadence.

    Emits an ``admin.secrets.health`` audit event so the audit
    chain records every probe — operators who poll this from a
    SIEM get a heartbeat that the secrets layer is being checked.
    """
    actor = parse_actor(user)
    with get_session() as session:
        report = check_health(session)
        record_event(
            session=session,
            event_type="admin.secrets.health",
            actor=user,
            outcome=("success" if report.healthy else "failure"),
            details={
                "actor_id": str(actor),
                "total_rows": report.total,
                "total_undecryptable": report.total_undecryptable,
                "healthy": report.healthy,
            },
        )
    payload = report.to_dict()
    return SecretsHealthResponse(
        healthy=payload["healthy"],
        total_rows=payload["total_rows"],
        total_undecryptable=payload["total_undecryptable"],
        categories=[CategoryHealthResponse(**c) for c in payload["categories"]],
    )


class CategoryRotationResponse(BaseModel):
    label: str
    total: int
    rewrapped: int
    skipped_already_current: int
    skipped_null: int
    failed: int


class ReencryptResponse(BaseModel):
    total_rewrapped: int
    total_failed: int
    categories: list[CategoryRotationResponse]


@router.post(
    "/reencrypt",
    response_model=ReencryptResponse,
)
def reencrypt_secrets(
    user: AuthUser = Depends(require_system_admin),
) -> ReencryptResponse:
    """Re-encrypt every Fernet-wrapped row under the current
    ``LODGE_SECRET_KEY``.

    Requires ``LODGE_PREVIOUS_SECRET_KEY`` env var (the value the
    rows were last encrypted under). Without it, returns 412 so
    the operator sees the missing prerequisite. The previous key
    is read from os.environ on every call — never persisted to
    the row, never logged.

    Idempotent: rows that already decrypt under the current key
    are skipped, so re-running after a partial-rotation failure
    completes the rest without disturbing the successful rows.

    Emits ``admin.secrets.reencrypt`` audit (counts only — no key
    material, no row identifiers) so the rotation event is durable
    in the chain.
    """
    previous_key = os.environ.get(PREVIOUS_KEY_ENV, "")
    if not previous_key:
        raise HTTPException(
            status_code=status.HTTP_412_PRECONDITION_FAILED,
            detail=(
                f"{PREVIOUS_KEY_ENV} is not set. Set it to the prior "
                "value of LODGE_SECRET_KEY (typically captured from the "
                "previous deployment env) before triggering re-encryption."
            ),
        )
    # /security: bound the env var so a runaway value can't be
    # hashed once per row across the entire encrypted-column set.
    # 256 chars matches the existing hmac_secret cap and is well
    # above any real Fernet master key length.
    if len(previous_key) > 256:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"{PREVIOUS_KEY_ENV} exceeds the 256-character cap. "
                "Reset to the actual previous LODGE_SECRET_KEY value."
            ),
        )
    actor = parse_actor(user)
    with get_session() as session:
        try:
            report = reencrypt_all(session, previous_secret_key=previous_key)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        record_event(
            session=session,
            event_type="admin.secrets.reencrypt",
            actor=user,
            outcome=("success" if report.total_failed == 0 else "failure"),
            details={
                "actor_id": str(actor),
                "total_rewrapped": report.total_rewrapped,
                "total_failed": report.total_failed,
            },
        )
    payload = report.to_dict()
    return ReencryptResponse(
        total_rewrapped=payload["total_rewrapped"],
        total_failed=payload["total_failed"],
        categories=[CategoryRotationResponse(**c) for c in payload["categories"]],
    )


__all__ = ["router"]
