"""Evidence-gated repair coverage for application-caused chain mutations."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ops.audit_chain import (
    assign_append_timestamp,
    compute_row_hash,
    normalize_row_timestamps_for_hash,
    reset_chain_watermark,
    verify_chain,
)
from backend.core.ops.audit_chain_maintenance import (
    ACTOR_SET_NULL,
    BOTH_KNOWN_MUTATIONS,
    TENANT_PURGE_DELETION,
    TENANT_STAMP_AFTER_HASH,
    AuditChainRepairError,
    analyze_known_mutations,
    repair_known_mutations,
)
from backend.core.ops.audit_log import record_event
from backend.models.audit.logs import AuditLog
from backend.models.events.domain_events import DomainEvent
from backend.tests.support.audit_chain_tampering import audit_chain_tampering, reset_audit_chain

pytestmark = pytest.mark.unit


def _reset(session: Session) -> None:
    session.execute(text("DELETE FROM domain_events WHERE verb = 'tenant.purged'"))
    session.execute(text("DELETE FROM audit_chain_verifications"))
    reset_audit_chain(session)


def _emit(session: Session, event_type: str, **kwargs) -> AuditLog:
    record_event(session=session, event_type=event_type, required=True, **kwargs)
    return session.scalars(select(AuditLog).where(AuditLog.event_type == event_type)).one()


def _mutate_known_cases(session: Session) -> tuple[AuditLog, AuditLog, uuid.UUID]:
    deleted_actor = uuid.uuid4()
    actor_row = _emit(
        session,
        "login.success",
        actor_email="deleted@example.org",
    )
    with audit_chain_tampering(session):
        actor_row.actor_user_id = deleted_actor
        actor_row.row_hash = compute_row_hash(actor_row.prev_hash, actor_row)
        session.add(actor_row)
        session.commit()
    _emit(
        session,
        "admin.user.delete",
        target_type="user",
        target_id=str(deleted_actor),
        details={"email": "deleted@example.org"},
    )
    tenant_row = _emit(session, "asset.archive", actor_email="admin@example.org")

    with audit_chain_tampering(session):
        session.execute(
            text("UPDATE audit_log SET actor_user_id = NULL WHERE id = :id"),
            {"id": actor_row.id},
        )
        session.execute(
            text("UPDATE audit_log SET tenant_id = :tenant_id WHERE id = :id"),
            {"id": tenant_row.id, "tenant_id": uuid.uuid4()},
        )
        session.commit()
    session.expire_all()
    return actor_row, tenant_row, deleted_actor


def test_analyze_classifies_every_known_mutation(db_session: Session) -> None:
    _reset(db_session)
    _mutate_known_cases(db_session)

    analysis = analyze_known_mutations(db_session)

    assert analysis.repairable is True
    assert not analysis.link_issues
    assert not analysis.unexplained_mutations
    assert {issue.classification for issue in analysis.known_mutations} == {
        ACTOR_SET_NULL,
        TENANT_STAMP_AFTER_HASH,
    }


def test_analyze_classifies_combined_actor_and_tenant_mutation(
    db_session: Session,
) -> None:
    _reset(db_session)
    deleted_actor = uuid.uuid4()
    row = _emit(db_session, "login.success", actor_email="deleted@example.org")
    with audit_chain_tampering(db_session):
        row.actor_user_id = deleted_actor
        row.row_hash = compute_row_hash(row.prev_hash, row)
        db_session.add(row)
        db_session.commit()
    _emit(
        db_session,
        "admin.user.delete",
        target_type="user",
        target_id=str(deleted_actor),
        details={"email": "deleted@example.org"},
    )
    with audit_chain_tampering(db_session):
        db_session.execute(
            text(
                """
                UPDATE audit_log
                SET actor_user_id = NULL, tenant_id = :tenant_id
                WHERE id = :id
                """
            ),
            {"id": row.id, "tenant_id": uuid.uuid4()},
        )
        db_session.commit()

    analysis = analyze_known_mutations(db_session)

    assert analysis.repairable is True
    assert len(analysis.known_mutations) == 1
    assert analysis.known_mutations[0].classification == BOTH_KNOWN_MUTATIONS
    assert analysis.known_mutations[0].recovered_actor_user_id == str(deleted_actor)


def test_repair_preserves_evidence_and_rebuilds_verified_chain(
    db_session: Session,
    tmp_path: Path,
) -> None:
    _reset(db_session)
    actor_row, tenant_row, deleted_actor = _mutate_known_cases(db_session)
    evidence_path = tmp_path / "audit-chain-evidence.json"

    result = repair_known_mutations(db_session, evidence_path=evidence_path)

    assert evidence_path.stat().st_mode & 0o777 == 0o600
    assert result.actor_ids_restored == 1
    assert result.rows_rehashed > 0
    assert result.final_rows == 4
    assert verify_chain(db_session).ok is True
    db_session.expire_all()
    assert db_session.get(AuditLog, actor_row.id).actor_user_id == deleted_actor
    assert db_session.get(AuditLog, tenant_row.id).tenant_id is not None
    repair_event = db_session.scalars(
        select(AuditLog).where(AuditLog.event_type == "audit.chain.repair")
    ).one()
    assert repair_event.details["evidence_sha256"] == result.evidence_sha256


def test_repair_refuses_unexplained_payload_change(
    db_session: Session,
    tmp_path: Path,
) -> None:
    _reset(db_session)
    row = _emit(db_session, "suspicious.change", actor_email="admin@example.org")
    session_row = db_session.get(AuditLog, row.id)
    with audit_chain_tampering(db_session):
        session_row.details = {"changed": True}
        db_session.add(session_row)
        db_session.commit()

    with pytest.raises(AuditChainRepairError, match="unexplained"):
        repair_known_mutations(
            db_session,
            evidence_path=tmp_path / "must-not-exist.json",
        )

    assert not (tmp_path / "must-not-exist.json").exists()


def test_repair_refuses_broken_chain_link(
    db_session: Session,
    tmp_path: Path,
) -> None:
    _reset(db_session)
    _emit(db_session, "first.event")
    second = _emit(db_session, "second.event")
    with audit_chain_tampering(db_session):
        db_session.execute(
            text("UPDATE audit_log SET prev_hash = :hash WHERE id = :id"),
            {"id": second.id, "hash": "0" * 64},
        )
        db_session.commit()

    evidence_path = tmp_path / "must-not-exist.json"
    with pytest.raises(AuditChainRepairError, match="link breaks"):
        repair_known_mutations(db_session, evidence_path=evidence_path)

    assert not evidence_path.exists()


def test_repair_crosses_streaming_batch_boundary(
    db_session: Session,
    tmp_path: Path,
) -> None:
    _reset(db_session)
    previous: AuditLog | None = None
    rows: list[AuditLog] = []
    for index in range(1001):
        row = AuditLog(event_type=f"bulk.event.{index}")
        assign_append_timestamp(row, previous)
        normalize_row_timestamps_for_hash(row)
        row.prev_hash = previous.row_hash if previous is not None else None
        row.row_hash = compute_row_hash(row.prev_hash, row)
        rows.append(row)
        previous = row
    db_session.add_all(rows)
    db_session.commit()
    reset_chain_watermark(
        db_session,
        total_rows=len(rows),
        latest_hash=rows[-1].row_hash,
    )
    db_session.commit()
    with audit_chain_tampering(db_session):
        db_session.execute(
            text("UPDATE audit_log SET tenant_id = :tenant_id WHERE id = :id"),
            {"id": rows[0].id, "tenant_id": uuid.uuid4()},
        )
        db_session.commit()

    result = repair_known_mutations(
        db_session,
        evidence_path=tmp_path / "batch-boundary-evidence.json",
    )

    assert result.rows_rehashed == 1001
    assert result.final_rows == 1002
    assert verify_chain(db_session).ok is True


def test_repair_refuses_signed_watermark_tail_mismatch(
    db_session: Session,
    tmp_path: Path,
) -> None:
    _reset(db_session)
    actor_row, _, _ = _mutate_known_cases(db_session)
    last_row = db_session.scalars(
        select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
    ).first()
    with audit_chain_tampering(db_session):
        db_session.delete(last_row)
        db_session.commit()

    analysis = analyze_known_mutations(db_session)

    assert any(issue.row_id == str(actor_row.id) for issue in analysis.known_mutations)
    assert analysis.watermark_issue is not None
    assert analysis.repairable is False
    evidence_path = tmp_path / "must-not-exist.json"
    with pytest.raises(AuditChainRepairError, match="watermark failure"):
        repair_known_mutations(db_session, evidence_path=evidence_path)
    assert not evidence_path.exists()


def _purge_rows_like_old_tenant_purge(
    session: Session,
    rows: list[AuditLog],
    *,
    recorded_count: int,
) -> uuid.UUID:
    """Reproduce the pre-fix purge: delete the tenant's audit rows, record the count."""
    purged_tenant = uuid.uuid4()
    with audit_chain_tampering(session):
        session.execute(
            text("DELETE FROM audit_log WHERE id = ANY(:ids)"),
            {"ids": [row.id for row in rows]},
        )
    session.add(
        DomainEvent(
            verb="tenant.purged",
            tenant_id=None,
            payload={
                "tenant_id": str(purged_tenant),
                "expected_per_table": {"audit_log": recorded_count, "tenant_secrets": 1},
            },
        )
    )
    session.commit()
    session.expire_all()
    return purged_tenant


def test_analyze_explains_link_breaks_left_by_recorded_tenant_purge(
    db_session: Session,
) -> None:
    _reset(db_session)
    _emit(db_session, "first.event")
    purged_a = _emit(db_session, "purged.event.a")
    after_a = _emit(db_session, "after.first.gap")
    purged_b = _emit(db_session, "purged.event.b")
    _emit(db_session, "after.second.gap")
    purged_tenant = _purge_rows_like_old_tenant_purge(
        db_session, [purged_a, purged_b], recorded_count=2
    )

    analysis = analyze_known_mutations(db_session)

    assert analysis.repairable is True
    assert analysis.link_issues == ()
    assert analysis.watermark_issue is None
    assert analysis.purged_rows_missing == 2
    assert {issue.event_type for issue in analysis.purge_explained_links} == {
        "after.first.gap",
        "after.second.gap",
    }
    assert {issue.classification for issue in analysis.purge_explained_links} == {
        TENANT_PURGE_DELETION
    }
    assert [d.tenant_id for d in analysis.purge_deletions] == [str(purged_tenant)]
    assert after_a.id is not None


def test_repair_relinks_rows_across_recorded_tenant_purge(
    db_session: Session,
    tmp_path: Path,
) -> None:
    _reset(db_session)
    _emit(db_session, "first.event")
    purged = _emit(db_session, "purged.event")
    survivor = _emit(db_session, "survivor.event")
    purged_tenant = _purge_rows_like_old_tenant_purge(db_session, [purged], recorded_count=1)
    assert verify_chain(db_session).status == "tampered"

    result = repair_known_mutations(
        db_session,
        evidence_path=tmp_path / "purge-evidence.json",
        accepted_tenant_purges=frozenset({str(purged_tenant)}),
    )

    assert result.final_rows == 3
    assert verify_chain(db_session).ok is True
    db_session.expire_all()
    repair_event = db_session.scalars(
        select(AuditLog).where(AuditLog.event_type == "audit.chain.repair")
    ).one()
    assert repair_event.details["purge_relinked_rows"] == [str(survivor.id)]
    assert repair_event.details["purged_rows_missing"] == 1
    assert repair_event.details["tenant_purges"][0]["audit_rows_deleted"] == 1


def test_repair_refuses_deleted_rows_without_purge_record(
    db_session: Session,
    tmp_path: Path,
) -> None:
    _reset(db_session)
    _emit(db_session, "first.event")
    deleted = _emit(db_session, "deleted.event")
    _emit(db_session, "survivor.event")
    with audit_chain_tampering(db_session):
        db_session.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": deleted.id})
        db_session.commit()

    analysis = analyze_known_mutations(db_session)

    assert analysis.repairable is False
    assert analysis.purge_explained_links == ()
    evidence_path = tmp_path / "must-not-exist.json"
    with pytest.raises(AuditChainRepairError, match="link breaks"):
        repair_known_mutations(db_session, evidence_path=evidence_path)
    assert not evidence_path.exists()


def test_repair_refuses_when_purge_record_count_disagrees(
    db_session: Session,
    tmp_path: Path,
) -> None:
    _reset(db_session)
    _emit(db_session, "first.event")
    purged = _emit(db_session, "purged.event")
    _emit(db_session, "survivor.event")
    _purge_rows_like_old_tenant_purge(db_session, [purged], recorded_count=2)

    analysis = analyze_known_mutations(db_session)

    assert analysis.repairable is False
    assert analysis.link_issues
    evidence_path = tmp_path / "must-not-exist.json"
    with pytest.raises(AuditChainRepairError, match="link breaks"):
        repair_known_mutations(db_session, evidence_path=evidence_path)
    assert not evidence_path.exists()


def test_purge_records_before_last_repair_do_not_explain_new_gaps(
    db_session: Session,
    tmp_path: Path,
) -> None:
    _reset(db_session)
    _emit(db_session, "first.event")
    purged = _emit(db_session, "purged.event")
    _emit(db_session, "survivor.event")
    purged_tenant = _purge_rows_like_old_tenant_purge(db_session, [purged], recorded_count=1)
    repair_known_mutations(
        db_session,
        evidence_path=tmp_path / "first-repair.json",
        accepted_tenant_purges=frozenset({str(purged_tenant)}),
    )

    deleted = _emit(db_session, "deleted.after.repair")
    _emit(db_session, "survivor.after.repair")
    with audit_chain_tampering(db_session):
        db_session.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": deleted.id})
        db_session.commit()

    analysis = analyze_known_mutations(db_session)

    assert analysis.repairable is False
    assert analysis.purge_explained_links == ()


def test_repair_refuses_tenant_purge_the_operator_did_not_accept(
    db_session: Session,
    tmp_path: Path,
) -> None:
    # tenant.purged domain events are unsigned: someone with SQL access could
    # delete rows and forge a matching purge record. The operator must name it.
    _reset(db_session)
    _emit(db_session, "first.event")
    purged = _emit(db_session, "purged.event")
    _emit(db_session, "survivor.event")
    purged_tenant = _purge_rows_like_old_tenant_purge(db_session, [purged], recorded_count=1)

    evidence_path = tmp_path / "must-not-exist.json"
    with pytest.raises(AuditChainRepairError, match=str(purged_tenant)):
        repair_known_mutations(
            db_session,
            evidence_path=evidence_path,
            accepted_tenant_purges=frozenset({str(uuid.uuid4())}),
        )

    assert not evidence_path.exists()
    assert verify_chain(db_session).status == "tampered"
