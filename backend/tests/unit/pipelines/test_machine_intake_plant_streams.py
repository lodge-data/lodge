"""The default profile's part, location, robot, operator and agent decision streams."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone

import pytest

from backend.modules.machine_intake.config import IntakeMapping, parse_mapping
from backend.modules.machine_intake.decode import Delivery, decode_delivery
from backend.modules.machine_intake.interpret import Outcome, interpret
from backend.modules.machine_intake.profiles import machine_cell_profile

pytestmark = pytest.mark.unit

TS = 1772431200000
MES = "larkspur/plant1/cell1/mes"


def _mapping() -> IntakeMapping:
    return parse_mapping(copy.deepcopy(machine_cell_profile()))


def _event(event_type: str, event_id: str, **fields) -> Outcome:
    body = {"eventId": event_id, "eventType": event_type, "timestampMs": TS, **fields}
    delivery = Delivery(
        topic=f"{MES}/{event_type}",
        payload=json.dumps(body).encode(),
        transport="mqtt",
        received_at=datetime(2026, 3, 2, tzinfo=timezone.utc),
    )
    return interpret(_mapping(), [decode_delivery(delivery)])[0]


def _rows(outcome: Outcome) -> dict[str, dict]:
    assert outcome.disposition == "accepted", (outcome.disposition, outcome.code)
    return dict(outcome.rows)


def test_a_part_move_updates_the_part_and_names_both_places_as_locations() -> None:
    rows = _rows(
        _event(
            "material.part_moved",
            "m1",
            unit="WO-2101-001",
            wo="WO-2101",
            family="manifold",
            source="SUPPLIER",
            to="VMC1",
        )
    )

    assert set(rows) == {"parts", "locations"}
    part = rows["parts"]
    assert part["entity_key"] == "WO-2101-001"
    assert part["work_order"] == "WO-2101"
    assert part["part_family"] == "manifold"
    assert (part["location"], part["previous_location"]) == ("VMC1", "SUPPLIER")


def test_a_part_move_proposes_the_origin_and_the_destination_as_locations() -> None:
    outcome = _event("material.part_moved", "m1b", unit="U1", wo="W1", source="SUPPLIER", to="VMC1")

    # Ingest drops the ones that are machines, so only SUPPLIER becomes a location entity.
    assert [r["entity_key"] for n, r in outcome.rows if n == "locations"] == ["VMC1", "SUPPLIER"]


def test_a_move_between_the_same_place_proposes_it_once() -> None:
    outcome = _event("material.part_moved", "m3", unit="U1", wo="W", source="RACK", to="RACK")

    assert [r["entity_key"] for n, r in outcome.rows if n == "locations"] == ["RACK"]


def test_a_part_move_without_a_destination_records_the_part_and_its_origin_only() -> None:
    rows = _event("material.part_moved", "m2", unit="WO-1-001", wo="WO-1", source="RAW").rows

    by_stream = {}
    for name, row in rows:
        by_stream.setdefault(name, []).append(row)
    assert set(by_stream) == {"parts"}
    assert by_stream["parts"][0]["location"] is None
    assert by_stream["parts"][0]["previous_location"] == "RAW"


def test_a_robot_action_is_recorded_as_time_series_on_the_robot_machine() -> None:
    outcome = _event(
        "cobot.action",
        "c1",
        device="COBOT1",
        action="load",
        machine="VMC1",
        unit="WO-2101-001",
        source="WIP:mill",
        to="VMC1",
        duration_s=12.5,
    )

    assert [name for name, _ in outcome.rows] == ["machines"]
    robot = _rows(outcome)["machines"]
    assert robot["entity_key"] == "COBOT1"
    assert robot["last_event"] == "cobot.action"
    assert robot["last_action"] == "load"
    assert robot["served_machine"] == "VMC1"
    assert robot["current_part"] == "WO-2101-001"
    assert (robot["action_from"], robot["action_to"]) == ("WIP:mill", "VMC1")
    assert robot["action_seconds"] == 12.5


def test_no_stream_creates_an_entity_per_robot_action() -> None:
    types = {s.entity_type for s in _mapping().streams}

    assert "robot_action" not in types


def test_operator_assignment_and_release_drive_the_operator_state() -> None:
    assigned = _rows(
        _event("operator.assigned", "o1", device="VMC1", operator="Dana", activity="setup")
    )["operators"]
    released = _rows(
        _event("operator.released", "o2", device="VMC1", operator="Dana", activity="setup")
    )["operators"]

    assert assigned["entity_key"] == "Dana"
    assert (assigned["station"], assigned["activity"]) == ("VMC1", "setup")
    operators = next(s for s in _mapping().streams if s.name == "operators")
    assert operators.state is not None
    assert operators.state.map[assigned["assignment"]] == "working"
    assert operators.state.map[released["assignment"]] == "available"


def test_an_agent_decision_records_who_what_target_outcome_and_rationale() -> None:
    rows = _rows(
        _event(
            "agent.action",
            "a1",
            actor="dispatcher-forecast",
            action="expedite",
            args={"wo": "WO-2102"},
            ok=True,
            message="WO-2102 expedited",
            reason="forecast: expediting WO-2102 cuts total tardiness by 12 min",
        )
    )

    assert set(rows) == {"agent_decisions"}
    decision = rows["agent_decisions"]
    assert decision["entity_key"] == "a1"
    assert decision["entity_name"] == "dispatcher-forecast: expedite (a1)"
    assert decision["actor"] == "dispatcher-forecast"
    assert decision["action"] == "expedite"
    assert decision["outcome"] == "true"
    assert decision["target_work_order"] == "WO-2102"
    assert decision["target_machine"] is None
    assert decision["rationale"].startswith("forecast: expediting WO-2102")
    assert json.loads(decision["arguments"]) == {"wo": "WO-2102"}
    assert "confidence" not in decision


def test_a_refused_decision_maps_to_the_refused_state_and_keeps_every_argument() -> None:
    row = _rows(
        _event(
            "agent.action",
            "a2",
            actor="dispatcher-forecast",
            action="resequence",
            args={"queue": "mill", "order": ["WO-1", "WO-2"]},
            ok=False,
            message="no waiting work for ['WO-2'] in mill",
            reason="",
        )
    )["agent_decisions"]

    decisions = next(s for s in _mapping().streams if s.name == "agent_decisions")
    assert decisions.state is not None
    assert decisions.state.map[row["outcome"]] == "refused"
    assert row["target_queue"] == "mill"
    assert json.loads(row["arguments"])["order"] == ["WO-1", "WO-2"]
    assert row["rationale"] is None


def test_a_machine_targeting_decision_names_the_machine() -> None:
    row = _rows(
        _event(
            "agent.action",
            "a3",
            actor="x",
            action="move_job",
            args={"wo": "WO-3", "machine": "VMC2"},
            ok=True,
        )
    )["agent_decisions"]

    assert (row["target_work_order"], row["target_machine"]) == ("WO-3", "VMC2")


def test_every_new_relationship_names_a_field_and_a_stream_in_the_profile() -> None:
    mapping = _mapping()
    declared = {
        (s.name, rel.relationship_type, rel.target_stream)
        for s in mapping.streams
        for rel in s.relationships
    }

    assert {
        ("parts", "part_of_work_order", "work_orders"),
        ("parts", "moved_to_station", "machines"),
        ("parts", "moved_from_station", "machines"),
        ("machines", "served_machine", "machines"),
        ("machines", "handled_part", "parts"),
        ("operators", "works_at", "machines"),
        ("agent_decisions", "concerns_work_order", "work_orders"),
        ("agent_decisions", "concerns_machine", "machines"),
    } <= declared
    fallbacks = {
        rel.relationship_type: rel.fallback_streams
        for stream in mapping.streams
        for rel in stream.relationships
    }
    assert fallbacks["moved_to_station"] == fallbacks["moved_from_station"] == ["locations"]
    types = [rel.relationship_type for s in mapping.streams for rel in s.relationships]
    assert len(types) == len(set(types)), "a relationship type name may serve one endpoint pair"
