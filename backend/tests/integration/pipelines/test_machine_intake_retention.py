"""The raw ledger, idempotency and tenant isolation of machine intake."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.connectors.machine_intake import MachineIntakeSource, MachineRawEnvelope
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.machine_intake.decode import Delivery
from backend.modules.machine_intake.ingest import process_batch
from backend.modules.machine_intake.retention import KEY_CONFLICT, payload_bytes
from backend.tests.integration.pipelines.machine_intake_helpers import (
    LiveWindows,
    deliveries,
    make_connector,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]

TOPIC = "spBv1.0/larkspur/DDATA/cell1/VMC1"
MES = "larkspur/plant1/cell1/mes"


def _telemetry(load: float, *, seq: int = 1, timestamp: int = 1772431200000) -> dict:
    return {
        "topic": TOPIC,
        "payload": {
            "timestamp": timestamp,
            "seq": seq,
            "metrics": [
                {"name": "Execution", "value": "RUN"},
                {"name": "Spindle/LoadPct", "value": load},
            ],
        },
    }


def _envelopes(session: Session, source_id) -> list[MachineRawEnvelope]:
    return list(
        session.exec(
            select(MachineRawEnvelope)
            .where(col(MachineRawEnvelope.source_id) == source_id)
            .order_by(col(MachineRawEnvelope.received_at), col(MachineRawEnvelope.message_key))
        ).all()
    )


def test_every_payload_is_retained_byte_for_byte_whatever_happens_to_it_next(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, source, ctx, _ = make_connector(db_session, project)
    exact = (
        b'{"timestamp": 1772431200000,  "seq": 1, "metrics": [{"name":"Execution","value":"RUN"}]}'
    )
    batch = [
        Delivery(TOPIC, exact, "mqtt", datetime.now(timezone.utc)),
        Delivery(
            f"{MES}/quality.audit_logged",
            b'{"eventId":"e1","eventType":"quality.audit_logged"}',
            "http",
            datetime.now(timezone.utc),
        ),
        Delivery(TOPIC, b"\x08\x01protobuf", "mqtt", datetime.now(timezone.utc)),
    ]

    result = process_batch(session_factory, ctx, batch)

    assert [item.status for item in result.results] == ["accepted", "ignored", "rejected"]
    stored = {row.topic + row.disposition: row for row in _envelopes(db_session, source.id)}
    assert payload_bytes(stored[TOPIC + "accepted"]) == exact
    assert stored[f"{MES}/quality.audit_logged" + "ignored"].rejection_code == "no_matching_stream"
    assert payload_bytes(stored[TOPIC + "rejected"]) == b"\x08\x01protobuf"
    assert stored[TOPIC + "rejected"].rejection_code == "unsupported_payload_encoding"
    refreshed = db_session.get(MachineIntakeSource, source.id)
    assert refreshed is not None
    assert (
        refreshed.messages_received,
        refreshed.messages_accepted,
        refreshed.messages_ignored,
        refreshed.messages_rejected,
    ) == (3, 1, 1, 1)
    assert refreshed.rejection_counts == {
        "no_matching_stream": 1,
        "unsupported_payload_encoding": 1,
    }


def test_a_redelivered_message_is_a_duplicate_and_adds_no_row(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, source, ctx, _ = make_connector(db_session, project)
    record = _telemetry(40.0)

    first = process_batch(session_factory, ctx, deliveries([record]))
    again = process_batch(session_factory, ctx, deliveries([record, record]))

    assert [i.status for i in first.results] == ["accepted"]
    assert [i.status for i in again.results] == ["duplicate", "duplicate"]
    assert len(_envelopes(db_session, source.id)) == 1
    refreshed = db_session.get(MachineIntakeSource, source.id)
    assert refreshed is not None and refreshed.messages_duplicate == 2


def test_a_different_payload_under_a_used_key_is_kept_apart_and_never_applied(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, source, ctx, _ = make_connector(db_session, project)
    process_batch(session_factory, ctx, deliveries([_telemetry(40.0)]))

    result = process_batch(session_factory, ctx, deliveries([_telemetry(99.0)]))

    assert [(i.status, i.code) for i in result.results] == [("rejected", KEY_CONFLICT)]
    rows = _envelopes(db_session, source.id)
    assert len(rows) == 2
    original = next(row for row in rows if row.disposition == "accepted")
    assert json.loads(payload_bytes(original))["metrics"][1]["value"] == 40.0
    conflict = next(row for row in rows if row.disposition == "rejected")
    assert conflict.rejection_code == KEY_CONFLICT and "#conflict:" in conflict.message_key
    windows = LiveWindows(session_factory, ctx)
    assert windows.run() == 1


def test_a_conflict_inside_one_batch_keeps_the_first_and_rejects_the_second(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, source, ctx, _ = make_connector(db_session, project)

    result = process_batch(session_factory, ctx, deliveries([_telemetry(40.0), _telemetry(41.0)]))

    assert [i.status for i in result.results] == ["accepted", "rejected"]
    assert len(_envelopes(db_session, source.id)) == 2


def test_a_conflicting_redelivery_is_recorded_once(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, source, ctx, _ = make_connector(db_session, project)
    process_batch(session_factory, ctx, deliveries([_telemetry(40.0)]))
    process_batch(session_factory, ctx, deliveries([_telemetry(99.0)]))

    third = process_batch(session_factory, ctx, deliveries([_telemetry(99.0)]))

    assert [i.status for i in third.results] == ["duplicate"]
    assert len(_envelopes(db_session, source.id)) == 2


def test_the_ledger_refuses_updates_even_from_the_runtime_role(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, source, ctx, _ = make_connector(db_session, project)
    process_batch(session_factory, ctx, deliveries([_telemetry(40.0)]))

    with pytest.raises(DBAPIError, match="immutable"), db_session.begin_nested():
        db_session.execute(
            text("UPDATE machine_raw_envelopes SET payload = '\\x00'::bytea WHERE source_id = :id"),
            {"id": source.id},
        )


def test_everything_lands_in_the_sources_tenant_and_ambient_scope_is_restored(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, source, ctx, _ = make_connector(db_session, project)

    process_batch(session_factory, ctx, deliveries([_telemetry(40.0)]))
    LiveWindows(session_factory, ctx).run()

    assert get_tenant_id() is None
    assert {row.tenant_id for row in _envelopes(db_session, source.id)} == {project.tenant_id}
    entities = db_session.exec(select(Entity).where(col(Entity.project_id) == project.id)).all()
    assert entities and {entity.tenant_id for entity in entities} == {project.tenant_id}


def test_another_tenant_cannot_see_or_write_a_sources_messages(
    db_session: Session, session_factory, project: Project, provisioned_tenant
) -> None:
    _connector, source, ctx, _ = make_connector(db_session, project)
    process_batch(session_factory, ctx, deliveries([_telemetry(40.0)]))

    source_id, project_id, tenant_id = source.id, project.id, project.tenant_id
    other_tenant_id = provisioned_tenant.id
    with tenant_scope(other_tenant_id):
        visible = db_session.exec(
            select(MachineRawEnvelope).where(col(MachineRawEnvelope.source_id) == source_id)
        ).all()
        sources = db_session.exec(select(MachineIntakeSource)).all()
        with pytest.raises(DBAPIError), db_session.begin_nested():
            db_session.execute(
                text(
                    "INSERT INTO machine_raw_envelopes (id, tenant_id, project_id, source_id, "
                    "message_key, transport, topic, received_at, content_hash, size_bytes, "
                    "payload, disposition) VALUES (gen_random_uuid(), :tenant, :project, :source, "
                    "'forged', 'http', 't', now(), repeat('a', 64), 1, '\\x7b7d'::bytea, "
                    "'accepted')"
                ),
                {"tenant": tenant_id, "project": project_id, "source": source_id},
            )

    assert visible == []
    assert source_id not in {row.id for row in sources}


def test_payloads_are_stored_compressed_and_verified_against_their_digest(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, source, ctx, _ = make_connector(db_session, project)
    record = _telemetry(40.0)
    process_batch(session_factory, ctx, deliveries([record]))

    [row] = _envelopes(db_session, source.id)

    assert row.payload_encoding == "zlib"
    assert row.payload != json.dumps(record["payload"], separators=(",", ":")).encode()
    assert row.size_bytes == len(payload_bytes(row))


def test_clearing_the_cursor_reapplies_retained_messages_from_the_compressed_ledger(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, _source, ctx, _ = make_connector(db_session, project)
    process_batch(session_factory, ctx, deliveries([_telemetry(40.0)]))
    windows = LiveWindows(session_factory, ctx)
    assert windows.run() == 1
    machines_before = db_session.exec(
        select(Entity).where(col(Entity.project_id) == project.id)
    ).all()

    windows.reset_cursor()
    assert windows.run() == 1

    machines_after = db_session.exec(
        select(Entity).where(col(Entity.project_id) == project.id)
    ).all()
    assert {entity.id for entity in machines_after} == {entity.id for entity in machines_before}
