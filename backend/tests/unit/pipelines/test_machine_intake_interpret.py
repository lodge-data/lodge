"""Mapping: which messages become which rows, and why the rest are ignored or rejected."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone

import pytest

from backend.modules.machine_intake import interpret as codes
from backend.modules.machine_intake.config import parse_mapping
from backend.modules.machine_intake.decode import Delivery, decode_delivery
from backend.modules.machine_intake.interpret import Outcome, interpret
from backend.modules.machine_intake.profiles import machine_cell_profile

pytestmark = pytest.mark.unit

TS = 1772431200000
MES = "larkspur/plant1/cell1/mes"


def _mapping(**changes):
    raw = copy.deepcopy(machine_cell_profile())
    raw.update(changes)
    return parse_mapping(raw)


def _run(topic: str, body: dict, mapping=None) -> Outcome:
    delivery = Delivery(
        topic=topic,
        payload=json.dumps(body).encode(),
        transport="mqtt",
        received_at=datetime(2026, 3, 2, tzinfo=timezone.utc),
    )
    return interpret(mapping or _mapping(), [decode_delivery(delivery)])[0]


def _ddata(*metrics: tuple[str, object], timestamp: int | None = TS, verb: str = "DDATA") -> tuple:
    body: dict = {
        "seq": 3,
        "metrics": [{"name": name, "value": value} for name, value in metrics],
    }
    if timestamp is not None:
        body["timestamp"] = timestamp
    return f"spBv1.0/larkspur/{verb}/cell1/VMC1", body


def test_machine_telemetry_becomes_one_typed_row_for_the_device() -> None:
    topic, body = _ddata(
        ("Execution", "RUN"), ("Spindle/LoadPct", 61.5), ("Spindle/RPM", 8000), ("Part/Count", 4)
    )

    outcome = _run(topic, body)

    assert outcome.disposition == "accepted"
    [(stream, row)] = outcome.rows
    assert stream == "machines"
    assert row["entity_key"] == "VMC1"
    assert row["observed_at"] == "2026-03-02T06:00:00.000+00:00"
    assert row["execution"] == "RUN"
    assert row["spindle_load_pct"] == 61.5 and isinstance(row["spindle_load_pct"], float)
    assert row["part_count"] == 4.0
    assert row["source_message_key"] == "sp/larkspur/cell1/VMC1/DDATA/1772431200000/3"


def test_a_device_death_certificate_marks_the_machine_offline() -> None:
    topic, body = _ddata(("Device/Label", "Mill"), verb="DDEATH")

    [(_, row)] = _run(topic, body).rows

    assert row["execution"] == "OFFLINE"


def test_a_metric_the_mapping_does_not_name_is_counted_not_hidden() -> None:
    topic, body = _ddata(("Execution", "IDLE"), ("Coolant/Temp", 31.2))

    outcome = _run(topic, body)

    assert outcome.disposition == "accepted"
    assert outcome.unmapped_metrics == 1


def test_a_message_with_only_unmapped_metrics_is_ignored_with_a_reason() -> None:
    topic, body = _ddata(("Coolant/Temp", 31.2))

    outcome = _run(topic, body)

    assert (outcome.disposition, outcome.code) == ("ignored", codes.NO_MAPPED_VALUES)


def test_a_value_that_cannot_be_read_as_its_type_is_dropped_and_counted() -> None:
    topic, body = _ddata(("Execution", "RUN"), ("Spindle/LoadPct", "not a number"))

    outcome = _run(topic, body)

    [(_, row)] = outcome.rows
    assert row["spindle_load_pct"] is None
    assert outcome.invalid_values == 1


def test_a_boolean_is_not_a_number() -> None:
    topic, body = _ddata(("Execution", "RUN"), ("Power/kW", True))

    [(_, row)] = _run(topic, body).rows

    assert row["power_kw"] is None


def test_a_number_that_overflows_to_infinity_is_not_stored() -> None:
    payload = b'{"timestamp":1772431200000,"metrics":[{"name":"Execution","value":"RUN"},'
    payload += b'{"name":"Power/kW","value":1e999}]}'
    delivery = Delivery(
        "spBv1.0/larkspur/DDATA/cell1/VMC1",
        payload,
        "mqtt",
        datetime(2026, 3, 2, tzinfo=timezone.utc),
    )

    [outcome] = interpret(_mapping(), [decode_delivery(delivery)])

    [(_, row)] = outcome.rows
    assert row["power_kw"] is None and outcome.invalid_values == 1


def test_a_missing_device_timestamp_is_rejected_not_invented() -> None:
    topic, body = _ddata(("Execution", "RUN"), timestamp=None)

    outcome = _run(topic, body)

    assert (outcome.disposition, outcome.code) == ("rejected", codes.MISSING_TIMESTAMP)


def test_an_impossible_timestamp_is_rejected() -> None:
    topic, body = _ddata(("Execution", "RUN"), timestamp=5)

    assert _run(topic, body).code == codes.INVALID_TIMESTAMP


def test_a_group_outside_the_allowlist_is_rejected_as_unknown() -> None:
    topic, body = _ddata(("Execution", "RUN"))

    outcome = _run(topic, body, _mapping(allowed_groups=["some-other-plant"]))

    assert (outcome.disposition, outcome.code) == ("rejected", codes.GROUP_NOT_ALLOWED)


def test_a_work_order_event_updates_the_order_named_in_the_message() -> None:
    body = {
        "eventId": "plant1-17",
        "eventType": "work_order.released",
        "timestampMs": TS,
        "wo": "WO-2101",
        "qty": 20,
        "due": "2026-03-02T06:56:40.000Z",
        "customer": "Meridian Fluid Power",
        "priority": 0,
    }

    [(stream, row)] = _run(f"{MES}/work_order.released", body).rows

    assert stream == "work_orders"
    assert row["entity_key"] == "WO-2101"
    assert row["status"] == "work_order.released"
    assert row["quantity"] == 20.0 and row["priority"] == 0.0
    assert row["customer"] == "Meridian Fluid Power"


def test_one_event_can_feed_two_streams() -> None:
    body = {
        "eventId": "e1",
        "eventType": "production.cycle_completed",
        "timestampMs": TS,
        "device": "SAW1",
        "wo": "WO-2101",
        "unit": "WO-2101-001",
        "part_count": 3,
    }

    outcome = _run(f"{MES}/production.cycle_completed", body)

    [(stream, row)] = outcome.rows
    assert stream == "machines"
    assert row["entity_key"] == "SAW1"
    assert row["current_work_order"] == "WO-2101"
    assert row["part_count"] == 3.0
    assert row["last_event"] == "production.cycle_completed"


def test_an_inspection_is_identified_by_part_and_attempt() -> None:
    body = {
        "eventId": "e9",
        "eventType": "quality.inspection_result",
        "timestamp": "2026-03-02T06:53:00.000Z",
        "device": "CMM1",
        "wo": "WO-2101",
        "unit": "WO-2101-001",
        "attempt": 2,
        "result": "FAIL",
        "deviation_mm": 0.031,
        "origin_machine": "VMC1",
    }

    [(stream, row)] = _run(f"{MES}/quality.inspection_result", body).rows

    assert stream == "inspections"
    assert row["entity_key"] == "WO-2101-001#2"
    assert row["result"] == "FAIL"
    assert row["origin_machine"] == "VMC1"
    assert row["deviation_mm"] == 0.031


def test_an_event_missing_its_identity_field_is_rejected() -> None:
    body = {"eventId": "e2", "eventType": "work_order.released", "timestampMs": TS}

    outcome = _run(f"{MES}/work_order.released", body)

    assert (outcome.disposition, outcome.code) == ("rejected", codes.MISSING_IDENTITY)


def test_an_event_nobody_mapped_is_ignored_and_stays_retained_for_later() -> None:
    body = {"eventId": "e3", "eventType": "quality.audit_logged", "timestampMs": TS, "who": "x"}

    outcome = _run(f"{MES}/quality.audit_logged", body)

    assert (outcome.disposition, outcome.code) == ("ignored", codes.NO_MATCHING_STREAM)


def test_an_event_on_a_topic_outside_the_selector_is_not_matched() -> None:
    body = {"eventId": "e4", "eventType": "work_order.released", "timestampMs": TS, "wo": "WO-1"}

    outcome = _run("other/namespace/work_order.released", body)

    assert outcome.code == codes.NO_MATCHING_STREAM


def test_first_present_source_wins_for_a_field_with_several_sources() -> None:
    topic, body = _ddata(("Tool/Number", 4))
    [(_, from_metric)] = _run(topic, body).rows
    event = {
        "eventId": "e5",
        "eventType": "machine.tool_changed",
        "timestampMs": TS,
        "device": "VMC1",
        "tool_no": 5,
    }
    [(_, from_event)] = _run(f"{MES}/machine.tool_changed", event).rows

    assert from_metric["tool_number"] == 4.0
    assert from_event["tool_number"] == 5.0


def test_a_message_that_could_not_be_decoded_keeps_its_decode_code() -> None:
    delivery = Delivery("plant/mes/x", b"<xml/>", "http", datetime(2026, 3, 2, tzinfo=timezone.utc))

    [outcome] = interpret(_mapping(), [decode_delivery(delivery)])

    assert (outcome.disposition, outcome.code) == ("rejected", "payload_not_json")


def test_a_body_too_deep_to_walk_is_rejected_not_a_crash(monkeypatch) -> None:
    def too_deep(*_args):
        raise RecursionError

    monkeypatch.setattr(codes, "_map_message", too_deep)
    topic, body = _ddata(("Execution", "RUN"))

    outcome = _run(topic, body)

    assert (outcome.disposition, outcome.code) == ("rejected", "payload_too_deep")
