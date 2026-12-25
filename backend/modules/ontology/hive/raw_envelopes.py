"""Content-addressed source-of-record storage for signed Hive envelopes."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import text, tuple_
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_preflight import preflight_branch_writes
from backend.models.knowledge.hive_raw_envelopes import HiveRawEnvelope
from backend.models.projects.projects import Project
from backend.modules.object_storage import ObjectNotFoundError, ObjectStorageBackend
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.ontology.hive.bridge_protocol import SAFE_OBSERVER

MAX_RAW_ENVELOPE_BYTES = 17 * 1024 * 1024


class RawEnvelopeIntegrityError(RuntimeError):
    """Stored bytes disagree with their immutable message identity or digest."""


@dataclass(frozen=True)
class RawEnvelopeInput:
    observer: str
    message_id: uuid.UUID
    modality: str
    topic: str
    captured_at: datetime
    received_at: datetime
    payload: bytes = field(repr=False)
    signing_key_fingerprint: str
    initial_disposition: str
    rejection_code: str | None = None


@dataclass(frozen=True)
class RawEnvelopeRetentionResult:
    inserted: int
    deduplicated: int


def retain_raw_envelopes(
    session: Session,
    *,
    project_id: uuid.UUID,
    envelopes: list[RawEnvelopeInput],
    storage: ObjectStorageBackend | None = None,
) -> RawEnvelopeRetentionResult:
    """Retain exact authenticated bytes before a bridge transaction can commit."""

    if not envelopes:
        return RawEnvelopeRetentionResult(inserted=0, deduplicated=0)
    preflight_branch_writes(
        operation="Hive raw-envelope retention",
        writes=("hive_raw_envelopes",),
    )
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    validated, batch_replays = _deduplicate_batch([_validate(row) for row in envelopes])
    identities = [(row.observer, row.message_id) for row in validated]

    # One project-level lock makes the batch query and object writes race-free
    # without paying for one advisory lock and one SELECT per sensor message.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"hive-raw-envelope:{project_id}"},
    )
    existing_rows = session.exec(
        select(HiveRawEnvelope)
        .where(col(HiveRawEnvelope.project_id) == project_id)
        .where(
            tuple_(
                col(HiveRawEnvelope.observer),
                col(HiveRawEnvelope.message_id),
            ).in_(identities)
        )
    ).all()
    existing = {(row.observer, row.message_id): row for row in existing_rows}
    object_storage = storage or get_object_storage()
    inserted = 0
    deduplicated = batch_replays

    for envelope in validated:
        digest = hashlib.sha256(envelope.payload).hexdigest()
        identity = (envelope.observer, envelope.message_id)
        prior = existing.get(identity)
        if prior is not None:
            _verify_existing(
                prior,
                envelope=envelope,
                tenant_id=project.tenant_id,
                storage=object_storage,
            )
            deduplicated += 1
            continue

        blob_key = f"internal/hive/raw/{project_id}/{envelope.message_id}/{digest}.json"
        with tenant_scope(project.tenant_id):
            try:
                orphaned = object_storage.get(blob_key)
            except ObjectNotFoundError:
                object_storage.put(
                    blob_key,
                    envelope.payload,
                    content_type="application/vnd.lodge.hive.signed+json",
                )
            else:
                if orphaned != envelope.payload:
                    raise RawEnvelopeIntegrityError(
                        f"object storage key collision for Hive message {envelope.message_id}"
                    )
        session.add(
            HiveRawEnvelope(
                tenant_id=project.tenant_id,
                project_id=project_id,
                observer=envelope.observer,
                message_id=envelope.message_id,
                modality=envelope.modality,
                topic=envelope.topic,
                captured_at=envelope.captured_at,
                received_at=envelope.received_at,
                content_hash=digest,
                signing_key_fingerprint=envelope.signing_key_fingerprint,
                size_bytes=len(envelope.payload),
                blob_key=blob_key,
                initial_disposition=envelope.initial_disposition,
                rejection_code=envelope.rejection_code,
            )
        )
        inserted += 1
    session.flush()
    return RawEnvelopeRetentionResult(
        inserted=inserted,
        deduplicated=deduplicated,
    )


def read_raw_envelope(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    observer: str,
    message_id: uuid.UUID,
    storage: ObjectStorageBackend | None = None,
) -> tuple[HiveRawEnvelope, bytes]:
    """Read exact bytes after enforcing tenant and project ownership."""

    project = session.get(Project, project_id)
    if project is None or project.tenant_id != tenant_id:
        raise LookupError(f"raw Hive envelope {observer}/{message_id} not found")
    statement = (
        select(HiveRawEnvelope)
        .where(col(HiveRawEnvelope.project_id) == project_id)
        .where(col(HiveRawEnvelope.observer) == observer)
        .where(col(HiveRawEnvelope.message_id) == message_id)
    )
    if tenant_id is None:
        statement = statement.where(col(HiveRawEnvelope.tenant_id).is_(None))
    else:
        statement = statement.where(col(HiveRawEnvelope.tenant_id) == tenant_id)
    row = session.exec(statement).one_or_none()
    if row is None:
        raise LookupError(f"raw Hive envelope {observer}/{message_id} not found")
    payload = _read_and_verify(row, tenant_id=tenant_id, storage=storage)
    return row, payload


def _validate(envelope: RawEnvelopeInput) -> RawEnvelopeInput:
    if not SAFE_OBSERVER.fullmatch(envelope.observer):
        raise ValueError("raw envelope observer is invalid")
    if envelope.modality not in {"camera", "ble"}:
        raise ValueError("raw envelope modality is invalid")
    if envelope.initial_disposition not in {"accepted", "rejected"}:
        raise ValueError("raw envelope disposition is invalid")
    if envelope.initial_disposition == "rejected" and not envelope.rejection_code:
        raise ValueError("rejected raw envelopes require a rejection code")
    if envelope.initial_disposition == "accepted" and envelope.rejection_code is not None:
        raise ValueError("accepted raw envelopes cannot carry a rejection code")
    if not envelope.payload or len(envelope.payload) > MAX_RAW_ENVELOPE_BYTES:
        raise ValueError("raw envelope payload size is invalid")
    if len(envelope.signing_key_fingerprint) != 64 or any(
        character not in "0123456789abcdef" for character in envelope.signing_key_fingerprint
    ):
        raise ValueError("raw envelope signing-key fingerprint is invalid")
    if len(envelope.topic) > 256 or not envelope.topic.startswith("hive/obs/"):
        raise ValueError("raw envelope topic is invalid")
    if envelope.captured_at.tzinfo is None or envelope.received_at.tzinfo is None:
        raise ValueError("raw envelope timestamps must be timezone-aware")
    return envelope


def _deduplicate_batch(
    envelopes: list[RawEnvelopeInput],
) -> tuple[list[RawEnvelopeInput], int]:
    unique: dict[tuple[str, uuid.UUID], RawEnvelopeInput] = {}
    replays = 0
    for envelope in envelopes:
        identity = (envelope.observer, envelope.message_id)
        prior = unique.get(identity)
        if prior is None:
            unique[identity] = envelope
            continue
        if (
            prior.payload != envelope.payload
            or prior.topic != envelope.topic
            or prior.modality != envelope.modality
            or prior.captured_at != envelope.captured_at
            or prior.signing_key_fingerprint != envelope.signing_key_fingerprint
            or prior.initial_disposition != envelope.initial_disposition
            or prior.rejection_code != envelope.rejection_code
        ):
            raise RawEnvelopeIntegrityError(
                f"Hive message identity {envelope.observer}/{envelope.message_id} "
                "was reused with different bytes or delivery context"
            )
        replays += 1
    return list(unique.values()), replays


def _verify_existing(
    row: HiveRawEnvelope,
    *,
    envelope: RawEnvelopeInput,
    tenant_id: uuid.UUID | None,
    storage: ObjectStorageBackend,
) -> None:
    expected_digest = hashlib.sha256(envelope.payload).hexdigest()
    if (
        row.content_hash != expected_digest
        or row.size_bytes != len(envelope.payload)
        or row.modality != envelope.modality
        or row.topic != envelope.topic
        or row.captured_at != envelope.captured_at
        or row.signing_key_fingerprint != envelope.signing_key_fingerprint
        or row.initial_disposition != envelope.initial_disposition
        or row.rejection_code != envelope.rejection_code
    ):
        raise RawEnvelopeIntegrityError(
            f"Hive message identity {row.observer}/{row.message_id} "
            "was reused with different bytes or delivery context"
        )
    payload = _read_and_verify(row, tenant_id=tenant_id, storage=storage)
    if payload != envelope.payload:
        raise RawEnvelopeIntegrityError(
            f"stored Hive message {row.observer}/{row.message_id} differs from redelivery"
        )


def _read_and_verify(
    row: HiveRawEnvelope,
    *,
    tenant_id: uuid.UUID | None,
    storage: ObjectStorageBackend | None,
) -> bytes:
    object_storage = storage or get_object_storage()
    with tenant_scope(tenant_id):
        payload = object_storage.get(row.blob_key)
    if len(payload) != row.size_bytes or hashlib.sha256(payload).hexdigest() != row.content_hash:
        raise RawEnvelopeIntegrityError(
            f"raw Hive envelope {row.observer}/{row.message_id} failed integrity verification"
        )
    return payload


__all__ = [
    "MAX_RAW_ENVELOPE_BYTES",
    "RawEnvelopeInput",
    "RawEnvelopeIntegrityError",
    "RawEnvelopeRetentionResult",
    "read_raw_envelope",
    "retain_raw_envelopes",
]
