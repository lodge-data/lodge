"""Secure inbound external-event trigger lifecycle and signature contract."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any

import jsonschema
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import decrypt_string, encrypt_string
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineExternalTriggerCredential,
    ManagedPipelineExternalTriggerDelivery,
    ManagedPipelineTrigger,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError

TRIGGER_PAYLOAD_FINGERPRINT_KEY = "external_trigger_payload"
SIGNATURE_VERSION = "v1"
SIGNATURE_TOLERANCE_SECONDS = 300
MAX_EXTERNAL_EVENT_BYTES = 256 * 1024
DEFAULT_RATE_LIMIT_PER_MINUTE = 120
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProvisionedExternalTrigger:
    trigger_id: uuid.UUID
    secret: str
    secret_hint: str


def provision_external_trigger(
    session: Session,
    *,
    trigger: ManagedPipelineTrigger,
) -> ProvisionedExternalTrigger:
    if trigger.trigger_type != "webhook":
        raise ManagedPipelineValidationError("only webhook triggers accept external events")
    secret = f"lodge_ext_{secrets.token_urlsafe(32)}"
    row = session.exec(
        select(ManagedPipelineExternalTriggerCredential).where(
            ManagedPipelineExternalTriggerCredential.trigger_id == trigger.id
        )
    ).first()
    if row is None:
        row = ManagedPipelineExternalTriggerCredential(
            tenant_id=trigger.tenant_id,
            project_id=trigger.project_id,
            trigger_id=trigger.id,
            secret_encrypted=encrypt_string(secret),
            secret_hint=secret[-6:],
        )
    else:
        row.secret_encrypted = encrypt_string(secret)
        row.secret_hint = secret[-6:]
    session.add(row)
    session.flush()
    return ProvisionedExternalTrigger(
        trigger_id=trigger.id,
        secret=secret,
        secret_hint=row.secret_hint,
    )


def verify_external_signature(
    credential: ManagedPipelineExternalTriggerCredential,
    *,
    timestamp: str,
    event_id: str,
    body: bytes,
    signature: str,
    now: float | None = None,
) -> None:
    try:
        signed_at = int(timestamp)
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError("invalid external event timestamp") from exc
    current = int(now if now is not None else time.time())
    if abs(current - signed_at) > SIGNATURE_TOLERANCE_SECONDS:
        raise ManagedPipelineValidationError(
            "external event timestamp is outside the replay window"
        )
    supplied = signature.removeprefix(f"{SIGNATURE_VERSION}=").strip().lower()
    if len(supplied) != 64:
        raise ManagedPipelineValidationError("invalid external event signature")
    secret = decrypt_string(credential.secret_encrypted)
    canonical = timestamp.encode() + b"." + event_id.encode() + b"." + body
    expected = hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(supplied, expected):
        raise ManagedPipelineValidationError("invalid external event signature")


def validate_external_payload(trigger: ManagedPipelineTrigger, payload: dict[str, Any]) -> None:
    schema = (trigger.config or {}).get("payload_schema")
    if not isinstance(schema, dict):
        raise ManagedPipelineValidationError("external trigger payload_schema is required")
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.validate(payload, schema)
    except jsonschema.SchemaError as exc:
        raise ManagedPipelineValidationError(
            f"invalid external trigger schema: {exc.message}"
        ) from exc
    except jsonschema.ValidationError as exc:
        path = ".".join(str(part) for part in exc.absolute_path)
        location = f" at {path}" if path else ""
        raise ManagedPipelineValidationError(
            f"external event payload is invalid{location}: {exc.message}"
        ) from exc


def external_credential(
    session: Session, trigger_id: uuid.UUID
) -> ManagedPipelineExternalTriggerCredential | None:
    return session.exec(
        select(ManagedPipelineExternalTriggerCredential).where(
            ManagedPipelineExternalTriggerCredential.trigger_id == trigger_id
        )
    ).first()


def external_delivery(
    session: Session, trigger_id: uuid.UUID, event_id: str
) -> ManagedPipelineExternalTriggerDelivery | None:
    return session.exec(
        select(ManagedPipelineExternalTriggerDelivery).where(
            ManagedPipelineExternalTriggerDelivery.trigger_id == trigger_id,
            ManagedPipelineExternalTriggerDelivery.event_id == event_id,
        )
    ).first()


def create_external_delivery(
    session: Session,
    *,
    trigger: ManagedPipelineTrigger,
    definition: ManagedPipelineDefinition,
    event_id: str,
    payload: dict[str, Any],
    payload_sha256: str,
) -> ManagedPipelineExternalTriggerDelivery:
    row = ManagedPipelineExternalTriggerDelivery(
        tenant_id=trigger.tenant_id,
        trigger_id=trigger.id,
        definition_id=definition.id,
        project_id=trigger.project_id,
        event_id=event_id,
        payload=payload,
        payload_sha256=payload_sha256,
        status="accepted",
    )
    session.add(row)
    session.flush()
    return row


def check_external_trigger_rate_limit(
    trigger_id: uuid.UUID,
    limit: int,
    *,
    now: float | None = None,
    redis_client=None,
) -> tuple[bool, int]:
    current = now if now is not None else time.time()
    if limit <= 0:
        return False, max(1, 60 - int(current) % 60)
    try:
        if redis_client is None:
            from backend.core.clients.redis import get_redis

            redis_client = get_redis()
        minute = int(current // 60)
        key = f"lodge:ratelimit:external_trigger:{trigger_id}:{minute}"
        pipe = redis_client.pipeline(transaction=False)
        pipe.incr(key)
        pipe.expire(key, 70)
        count, _ = pipe.execute()
        return int(count) <= limit, max(1, 60 - int(current) % 60)
    except Exception as exc:  # noqa: BLE001
        # Signature verification and idempotency still protect correctness;
        # preserve event intake during a transient Redis outage.
        logger.warning("external trigger rate limiter unavailable: %s; admitting", exc)
        return True, 0


__all__ = [
    "DEFAULT_RATE_LIMIT_PER_MINUTE",
    "MAX_EXTERNAL_EVENT_BYTES",
    "TRIGGER_PAYLOAD_FINGERPRINT_KEY",
    "check_external_trigger_rate_limit",
    "create_external_delivery",
    "external_credential",
    "external_delivery",
    "provision_external_trigger",
    "validate_external_payload",
    "verify_external_signature",
]
