"""The twin and the machine telemetry intake cannot drift apart.

The cellsim demo is published through the twin's own `Publisher` and `HttpSink`. The NDJSON bodies
it would POST go through the intake's envelope parser, decoder and interpreter with the intake's
default mapping. Nothing is mocked on the intake side: if the intake changes a metric name, an event
field or the topic shape, or the twin does, this test fails.
"""

from __future__ import annotations

import json
from collections import Counter

import pytest
from backend.modules.machine_intake.config import IntakeMapping, parse_mapping
from backend.modules.machine_intake.decode import decode_delivery
from backend.modules.machine_intake.http_envelope import MAX_BODY_BYTES, MAX_MESSAGES, parse_batch
from backend.modules.machine_intake.interpret import interpret
from backend.modules.machine_intake.profiles import machine_cell_profile

from cellsim import HttpSink, Publisher, TopicMap
from cellsim.demo import demo_cell


@pytest.fixture(scope="module")
def mapping() -> IntakeMapping:
    return parse_mapping(machine_cell_profile())


@pytest.fixture(scope="module")
def bodies() -> list[bytes]:
    """The request bodies the twin sends for a full demo run."""
    sent: list[bytes] = []

    def transport(url, body, headers):
        sent.append(body)
        return 200, {}, b"{}"

    cell, policy, plan = demo_cell(32)
    sink = HttpSink("https://lodge.example", "mti_contract", transport=transport)
    cell.listeners.append(Publisher([sink], TopicMap()))
    end = plan.window_start_s + plan.window_s
    while cell.now < end:
        cell.run_until(min(cell.now + 15.0, end))
        policy.step()
    cell.close()
    sink.close()
    return sent


@pytest.fixture(scope="module")
def outcomes(bodies, mapping):
    deliveries = []
    for body in bodies:
        deliveries.extend(parse_batch(body, "application/x-ndjson"))
    return interpret(mapping, [decode_delivery(d) for d in deliveries])


def test_every_request_is_a_valid_batch_within_the_intake_limits(bodies):
    assert len(bodies) > 1
    for body in bodies:
        assert len(body) <= MAX_BODY_BYTES
        deliveries = parse_batch(body, "application/x-ndjson")
        assert 0 < len(deliveries) <= MAX_MESSAGES
        for line in body.splitlines():
            assert set(json.loads(line)) == {"topic", "payload"}


def test_every_envelope_decodes_and_none_is_rejected(outcomes):
    assert len(outcomes) > 100
    rejected = [(o.decoded.delivery.topic, o.code) for o in outcomes if o.disposition == "rejected"]
    assert rejected == []


def test_no_twin_message_is_ignored(outcomes):
    """Every Sparkplug and MES family the twin publishes is mapped by the default profile."""
    ignored = [(o.decoded.delivery.topic, o.code) for o in outcomes if o.disposition == "ignored"]
    assert ignored == []


def test_every_mapped_stream_receives_rows(outcomes):
    streams = Counter(name for o in outcomes for name, _ in o.rows)
    assert streams["machines"] > 0
    assert streams["work_orders"] > 0
    assert streams["inspections"] > 0
    assert streams["parts"] > 0
    assert streams["locations"] > 0
    assert streams["operators"] > 0
    assert streams["agent_decisions"] > 0


def test_every_twin_metric_is_mapped_and_every_value_coerces(outcomes):
    assert sum(o.unmapped_metrics for o in outcomes) == 0
    assert sum(o.invalid_values for o in outcomes) == 0


def test_machine_execution_values_are_all_known_lifecycle_inputs(outcomes, mapping):
    machine = next(s for s in mapping.streams if s.name == "machines")
    seen = {
        row["execution"]
        for o in outcomes
        for name, row in o.rows
        if name == "machines" and row.get("execution") is not None
    }
    assert seen
    assert seen <= set(machine.state.map)


def test_inspection_results_map_to_lifecycle_states(outcomes, mapping):
    inspection = next(s for s in mapping.streams if s.name == "inspections")
    results = {row["result"] for o in outcomes for name, row in o.rows if name == "inspections"}
    assert {"PASS", "FAIL"} <= results
    assert results <= set(inspection.state.map)


def test_machine_identity_is_the_sparkplug_device(outcomes):
    keys = {row["entity_key"] for o in outcomes for name, row in o.rows if name == "machines"}
    assert {"VMC1", "LATHE1"} <= keys


def _rows(outcomes, stream):
    return [row for o in outcomes for name, row in o.rows if name == stream]


def test_every_part_move_updates_a_part_of_a_work_order_at_a_station(outcomes):
    moves = [o for o in outcomes if o.decoded.delivery.topic.endswith("material.part_moved")]
    assert moves
    for outcome in moves:
        rows = dict(outcome.rows)
        assert set(rows) == {"parts", "locations"}
        assert rows["parts"]["work_order"] and rows["parts"]["location"]


def test_part_movement_proposes_places_and_defers_machines_to_the_machine_stream(outcomes, mapping):
    locations = next(s for s in mapping.streams if s.name == "locations")
    assert locations.defer_identity_to == ["machines"]
    proposed = {row["entity_key"] for o in outcomes for n, row in o.rows if n == "locations"}
    machines = {row["entity_key"] for o in outcomes for n, row in o.rows if n == "machines"}
    # The twin sends machine ids as stations, so they are proposed as places here and dropped on
    # write because the machine entities exist. Real non-machine places remain.
    assert proposed & machines
    assert proposed - machines


def test_cobot_actions_are_time_series_on_the_robot_machine_not_entities(outcomes, mapping):
    assert "robot_action" not in {s.entity_type for s in mapping.streams}
    actions = [
        row
        for o in outcomes
        if o.decoded.delivery.topic.endswith("cobot.action")
        for n, row in o.rows
        if n == "machines"
    ]
    assert actions
    assert {row["last_action"] for row in actions} == {"load", "unload"}
    for row in actions:
        assert row["entity_key"] == "COBOT1"
        assert row["served_machine"] and row["current_part"]
        assert row["action_from"] and row["action_to"]
        assert row["action_seconds"] > 0


def test_operator_events_become_operator_state_at_a_station(outcomes, mapping):
    operators = next(s for s in mapping.streams if s.name == "operators")
    rows = _rows(outcomes, "operators")
    assert {row["assignment"] for row in rows} == {"operator.assigned", "operator.released"}
    assert {row["assignment"] for row in rows} <= set(operators.state.map)
    assert all(row["station"] for row in rows)


def test_agent_actions_become_decisions_with_actor_target_and_rationale(outcomes, mapping):
    decisions_stream = next(s for s in mapping.streams if s.name == "agent_decisions")
    decisions = _rows(outcomes, "agent_decisions")
    assert decisions
    for row in decisions:
        assert row["actor"] and row["action"]
        assert row["outcome"] in decisions_stream.state.map
        assert row["arguments"]
    expedites = [row for row in decisions if row["action"] == "expedite"]
    assert expedites and all(row["target_work_order"] for row in expedites)
    assert all(row["rationale"] for row in expedites)


def test_every_relationship_field_the_new_streams_declare_is_populated_by_the_twin(
    outcomes, mapping
):
    for stream in mapping.streams:
        if stream.name not in {"parts", "operators"}:
            continue
        rows = _rows(outcomes, stream.name)
        for rel in stream.relationships:
            assert any(row[rel.field] for row in rows), (stream.name, rel.relationship_type)
