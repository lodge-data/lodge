"""Every event maps to a real-plant message, and the run is deterministic from its seed."""

from __future__ import annotations

import json

from cell_helpers import DAY, make_cell
from cellsim import JsonlSink, Message, MqttSink, Publisher, TopicMap, WorkOrder
from cellsim.scenario import default_week


def rich_cell(seed: int = 4):
    cell = make_cell(default_week(seed=seed, orders=8), seed=seed, telemetry_period_s=300.0)
    cell.control.inject_breakdown("VMC1", 20000.0, 1800.0)
    cell.control.force_inspection_fail("WO-1001-001", "rework")
    cell.run_until(4 * DAY)
    cell.control.expedite("WO-1003")
    cell.control.schedule_maintenance("LATHE1", 4 * DAY + 100, 600)
    cell.run_until(5 * DAY)
    cell.close()
    return cell


def test_runs_are_identical_for_the_same_seed_and_differ_for_another():
    def trace(seed):
        return [(e.t, e.kind, e.device, e.data) for e in rich_cell(seed).log]

    assert trace(4) == trace(4)
    assert trace(4) != trace(5)


def test_every_event_kind_the_engine_emits_has_a_wire_mapping():
    cell = rich_cell()
    topics = TopicMap()
    kinds = {e.kind for e in cell.log}
    assert {"breakdown", "inspection_result", "agent_action", "cobot_action"} <= kinds
    for ev in cell.log:
        topics.message(ev)  # raises ValueError for an unmapped kind


def test_machine_data_is_sparkplug_style_and_mes_events_use_the_mes_namespace():
    cell = rich_cell()
    topics = TopicMap()
    msgs = [topics.message(e) for e in cell.log]
    sp = [m for m in msgs if m.topic.startswith("spBv1.0/")]
    mes = [m for m in msgs if not m.topic.startswith("spBv1.0/")]
    assert {m.topic.split("/")[2] for m in sp} == {"DBIRTH", "DDATA", "DDEATH"}
    assert all(m.topic.startswith("spBv1.0/larkspur-precision/D") for m in sp)
    data = next(m for m in sp if m.topic.endswith("DDATA/cell1/VMC1"))
    assert set(data.payload) == {"timestamp", "seq", "metrics"}
    metric = data.payload["metrics"][0]
    assert set(metric) == {"name", "timestamp", "dataType", "value"}
    assert all(m.topic.startswith("larkspur-precision/plant1/cell1/mes/") for m in mes)
    assert all({"eventId", "eventType", "timestamp"} <= set(m.payload) for m in mes)


def test_births_come_before_data_for_each_device_and_sequence_wraps_at_256():
    cell = rich_cell()
    topics = TopicMap()
    msgs = [topics.message(e) for e in cell.log]
    first = {}
    for m in msgs:
        if m.topic.startswith("spBv1.0/"):
            _, _, verb, _, device = m.topic.split("/")
            first.setdefault(device, verb)
    assert set(first.values()) == {"DBIRTH"}
    seqs = [m.payload["seq"] for m in msgs if m.topic.startswith("spBv1.0/")]
    assert max(seqs) == 255 and seqs[:3] == [0, 1, 2]


def test_state_metric_carries_the_execution_state_and_reason():
    cell = make_cell([WorkOrder("WO-1", "bracket", 6, due_s=DAY)])
    cell.run_until(DAY)
    topics = TopicMap()
    states = [
        topics.message(e) for e in cell.log if e.kind == "machine_state" and e.device == "VMC1"
    ]
    names = {mt["name"] for m in states for mt in m.payload["metrics"]}
    values = {
        mt["value"] for m in states for mt in m.payload["metrics"] if mt["name"] == "Execution"
    }
    assert {"Execution", "Execution/Reason"} <= names and {"RUN", "IDLE", "SETUP"} <= values


def test_jsonl_sink_writes_one_parseable_line_per_message(tmp_path):
    path = tmp_path / "events.jsonl"
    sink = JsonlSink(path)
    cell = make_cell([WorkOrder("WO-1", "bracket", 6, due_s=DAY)])
    cell.listeners.append(Publisher([sink]))
    cell.run_until(DAY)
    sink.close()
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert len(lines) == len(cell.log)
    assert all({"topic", "t", "payload"} == set(line) for line in lines)


def test_mqtt_sink_publishes_json_at_qos1_and_surfaces_failures():
    class Info:
        def __init__(self, rc):
            self.rc = rc

    class FakeClient:
        def __init__(self, rc=0):
            self.sent, self.rc = [], rc

        def publish(self, topic, payload, qos):
            self.sent.append((topic, json.loads(payload), qos))
            return Info(self.rc)

    client = FakeClient()
    MqttSink("unused", client=client)(Message("a/b", {"x": 1}, 0.0))
    assert client.sent == [("a/b", {"x": 1}, 1)]
    try:
        MqttSink("unused", client=FakeClient(rc=4))(Message("a/b", {}, 0.0))
    except RuntimeError as exc:
        assert "a/b" in str(exc)
    else:
        raise AssertionError("a failed publish must not be silent")


def test_unmapped_event_kind_is_an_error_not_a_silent_drop():
    import pytest

    from cellsim import Event

    with pytest.raises(ValueError):
        TopicMap().message(Event(1, 0.0, "made_up", None, {}))
