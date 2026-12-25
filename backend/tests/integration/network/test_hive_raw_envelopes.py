from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import BranchScopeViolation, selected_branch_scope
from backend.models.knowledge.hive_raw_envelopes import (
    HiveRawEnvelope,
    HiveRawEnvelopeMutationError,
)
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.hive.raw_envelopes import (
    RawEnvelopeInput,
    RawEnvelopeIntegrityError,
    read_raw_envelope,
    retain_raw_envelopes,
)

pytestmark = pytest.mark.integration

CAPTURED_AT = datetime(2026, 8, 21, 12, tzinfo=timezone.utc)


def _envelope(
    *,
    message_id: uuid.UUID | None = None,
    payload: bytes = b'{"message_id":"source-1","signature":"signed"}',
    disposition: str = "accepted",
) -> RawEnvelopeInput:
    return RawEnvelopeInput(
        observer="cam-a",
        message_id=message_id or uuid.uuid4(),
        modality="camera",
        topic="hive/obs/cam-a/tracklets",
        captured_at=CAPTURED_AT,
        received_at=CAPTURED_AT + timedelta(milliseconds=20),
        payload=payload,
        signing_key_fingerprint="b" * 64,
        initial_disposition=disposition,
        rejection_code="invalid_camera_report" if disposition == "rejected" else None,
    )


def test_raw_envelopes_round_trip_exact_bytes_and_deduplicate(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    storage = LocalFilesystemBackend(tmp_path)
    accepted = _envelope()
    rejected = _envelope(disposition="rejected")

    result = retain_raw_envelopes(
        db_session,
        project_id=project.id,
        envelopes=[accepted, rejected],
        storage=storage,
    )
    db_session.commit()

    assert (result.inserted, result.deduplicated) == (2, 0)
    rows = list(
        db_session.exec(
            select(HiveRawEnvelope).where(col(HiveRawEnvelope.project_id) == project.id)
        ).all()
    )
    assert len(rows) == 2
    assert {row.tenant_id for row in rows} == {project.tenant_id}
    assert {row.initial_disposition for row in rows} == {"accepted", "rejected"}

    manifest, restored = read_raw_envelope(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        observer=accepted.observer,
        message_id=accepted.message_id,
        storage=storage,
    )
    assert restored == accepted.payload
    assert manifest.size_bytes == len(accepted.payload)
    assert manifest.blob_key.startswith(f"internal/hive/raw/{project.id}/")

    with pytest.raises(LookupError, match="not found"):
        read_raw_envelope(
            db_session,
            tenant_id=uuid.uuid4(),
            project_id=project.id,
            observer=accepted.observer,
            message_id=accepted.message_id,
            storage=storage,
        )

    replay = retain_raw_envelopes(
        db_session,
        project_id=project.id,
        envelopes=[accepted],
        storage=storage,
    )
    db_session.commit()
    assert (replay.inserted, replay.deduplicated) == (0, 1)


def test_reused_message_identity_with_different_bytes_fails_closed(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    storage = LocalFilesystemBackend(tmp_path)
    message_id = uuid.uuid4()
    original = _envelope(message_id=message_id, payload=b'{"version":1}')
    retain_raw_envelopes(
        db_session,
        project_id=project.id,
        envelopes=[original],
        storage=storage,
    )
    db_session.commit()

    with pytest.raises(RawEnvelopeIntegrityError, match="reused with different bytes"):
        retain_raw_envelopes(
            db_session,
            project_id=project.id,
            envelopes=[_envelope(message_id=message_id, payload=b'{"version":2}')],
            storage=storage,
        )


def test_same_flush_replay_is_verified_without_a_second_manifest(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    storage = LocalFilesystemBackend(tmp_path)
    source = _envelope()

    result = retain_raw_envelopes(
        db_session,
        project_id=project.id,
        envelopes=[source, source],
        storage=storage,
    )
    db_session.commit()

    assert (result.inserted, result.deduplicated) == (1, 1)
    rows = db_session.exec(
        select(HiveRawEnvelope).where(col(HiveRawEnvelope.message_id) == source.message_id)
    ).all()
    assert len(rows) == 1


def test_same_flush_identity_conflict_fails_before_object_write(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    storage = LocalFilesystemBackend(tmp_path)
    message_id = uuid.uuid4()

    with pytest.raises(RawEnvelopeIntegrityError, match="different bytes or delivery context"):
        retain_raw_envelopes(
            db_session,
            project_id=project.id,
            envelopes=[
                _envelope(message_id=message_id, payload=b'{"version":1}'),
                _envelope(message_id=message_id, payload=b'{"version":2}'),
            ],
            storage=storage,
        )

    assert not list(tmp_path.rglob("*.json"))


def test_retrieval_fails_closed_when_stored_bytes_are_corrupted(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    storage = LocalFilesystemBackend(tmp_path)
    source = _envelope()
    retain_raw_envelopes(
        db_session,
        project_id=project.id,
        envelopes=[source],
        storage=storage,
    )
    db_session.commit()
    manifest = db_session.exec(
        select(HiveRawEnvelope).where(col(HiveRawEnvelope.message_id) == source.message_id)
    ).one()
    storage.put(manifest.blob_key, b"corrupted", content_type="application/octet-stream")

    with pytest.raises(RawEnvelopeIntegrityError, match="failed integrity verification"):
        read_raw_envelope(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            observer=source.observer,
            message_id=source.message_id,
            storage=storage,
        )


def test_branch_retention_fails_before_writing_object_bytes(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    storage = LocalFilesystemBackend(tmp_path)

    with selected_branch_scope(uuid.uuid4()):
        with pytest.raises(BranchScopeViolation, match="hive_raw_envelopes"):
            retain_raw_envelopes(
                db_session,
                project_id=project.id,
                envelopes=[_envelope()],
                storage=storage,
            )

    assert not list(tmp_path.rglob("*.json"))


def test_database_rejects_mutating_a_raw_envelope_manifest(
    db_session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    storage = LocalFilesystemBackend(tmp_path)
    source = _envelope()
    retain_raw_envelopes(
        db_session,
        project_id=project.id,
        envelopes=[source],
        storage=storage,
    )
    db_session.commit()
    row = db_session.exec(
        select(HiveRawEnvelope).where(col(HiveRawEnvelope.message_id) == source.message_id)
    ).one()

    row.topic = "hive/obs/cam-a/presence"
    db_session.add(row)
    with pytest.raises(HiveRawEnvelopeMutationError, match="hive_raw_envelopes are immutable"):
        db_session.commit()
    db_session.rollback()
