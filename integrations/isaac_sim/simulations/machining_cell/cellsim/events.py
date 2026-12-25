"""Event record and the real-plant wire shapes it is published in.

The engine emits `Event`s. `TopicMap` turns each into the message a plant would put on a broker:

* machine state and telemetry become Sparkplug-style DDATA messages (JSON metrics), one topic per
  device, `spBv1.0/<group>/DDATA/<node>/<device>`;
* MES facts (work orders, cycles, inspection, maintenance, material moves, agent actions) become
  JSON on `<enterprise>/<site>/<area>/mes/<event_type>`.

Sparkplug B on a real wire is protobuf. The metric names, types, topic namespace and BIRTH/DEATH
lifecycle here follow the specification, but the body is JSON so any consumer can read the log.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, TextIO

from cellsim.catalog import AREA, ENTERPRISE, EPOCH, SITE

SPARKPLUG_KINDS = {"machine_state", "telemetry", "device_birth", "device_death"}
# Event kind -> MES event_type. Anything not listed here and not Sparkplug is a programming error.
MES_TYPES = {
    "wo_released": "work_order.released",
    "wo_material_received": "work_order.material_received",
    "wo_started": "work_order.started",
    "wo_operation_completed": "work_order.operation_completed",
    "wo_completed": "work_order.completed",
    "wo_late": "work_order.late",
    "wo_priority_changed": "work_order.priority_changed",
    "cycle_started": "production.cycle_started",
    "cycle_completed": "production.cycle_completed",
    "setup_started": "production.setup_started",
    "setup_completed": "production.setup_completed",
    "inspection_result": "quality.inspection_result",
    "tool_changed": "machine.tool_changed",
    "breakdown": "machine.breakdown",
    "repaired": "machine.repaired",
    "maintenance_scheduled": "maintenance.scheduled",
    "maintenance_started": "maintenance.started",
    "maintenance_completed": "maintenance.completed",
    "part_moved": "material.part_moved",
    "cobot_action": "cobot.action",
    "operator_assigned": "operator.assigned",
    "operator_released": "operator.released",
    "agent_action": "agent.action",
}
_DATA_TYPES = {str: "String", bool: "Boolean", int: "Int64", float: "Double"}


@dataclass(frozen=True)
class Event:
    seq: int
    t: float  # simulated seconds since EPOCH
    kind: str
    device: str | None
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def iso(self) -> str:
        return iso_time(self.t)


_epoch = EPOCH


def set_epoch(when: datetime) -> None:
    """Anchor simulated time zero to a real instant, e.g. now, so a live consumer sees current
    timestamps. The plant calendar (shifts, weekdays) is unchanged."""
    global _epoch
    _epoch = when


def iso_time(t: float) -> str:
    return (_epoch + timedelta(seconds=t)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def epoch_ms(t: float) -> int:
    return int(round((_epoch.timestamp() + t) * 1000))


@dataclass(frozen=True)
class Message:
    topic: str
    payload: dict[str, Any]
    t: float


class TopicMap:
    """Event -> broker message. Holds the Sparkplug sequence counter (0..255, wraps)."""

    def __init__(self, enterprise: str = ENTERPRISE, site: str = SITE, area: str = AREA):
        self.enterprise, self.site, self.area = enterprise, site, area
        self._sp_seq = 0

    @property
    def mes_prefix(self) -> str:
        return f"{self.enterprise}/{self.site}/{self.area}/mes"

    def _sparkplug_topic(self, verb: str, device: str | None) -> str:
        base = f"spBv1.0/{self.enterprise}/{verb}/{self.area}"
        return base if device is None else f"{base}/{device}"

    def _next_seq(self) -> int:
        seq = self._sp_seq
        self._sp_seq = (self._sp_seq + 1) % 256
        return seq

    def message(self, ev: Event) -> Message:
        if ev.kind in SPARKPLUG_KINDS:
            return self._sparkplug(ev)
        if ev.kind in MES_TYPES:
            event_type = MES_TYPES[ev.kind]
            payload = {
                "eventId": f"{self.site}-{ev.seq:09d}",
                "eventType": event_type,
                "timestamp": ev.iso,
                "timestampMs": epoch_ms(ev.t),
                "site": self.site,
                "area": self.area,
                **({"device": ev.device} if ev.device else {}),
                **ev.data,
            }
            return Message(f"{self.mes_prefix}/{event_type}", payload, ev.t)
        raise ValueError(f"event kind {ev.kind!r} has no wire mapping")

    def _sparkplug(self, ev: Event) -> Message:
        verb = {"device_birth": "DBIRTH", "device_death": "DDEATH"}.get(ev.kind, "DDATA")
        ms = epoch_ms(ev.t)
        metrics = [self._metric(name, value, ms) for name, value in _metric_items(ev)]
        payload = {"timestamp": ms, "seq": self._next_seq(), "metrics": metrics}
        return Message(self._sparkplug_topic(verb, ev.device), payload, ev.t)

    @staticmethod
    def _metric(name: str, value: Any, ms: int) -> dict[str, Any]:
        return {"name": name, "timestamp": ms, "dataType": _DATA_TYPES[type(value)], "value": value}


_STATE_METRICS = (
    ("state", "Execution"),
    ("reason", "Execution/Reason"),
    ("wo", "Job/WorkOrder"),
    ("unit", "Job/Part"),
    ("operator", "Operator"),
)
_TELEMETRY_METRICS = (
    ("state", "Execution"),
    ("spindle_load_pct", "Spindle/LoadPct"),
    ("spindle_rpm", "Spindle/RPM"),
    ("tool_no", "Tool/Number"),
    ("tool_wear_pct", "Tool/WearPct"),
    ("power_kw", "Power/kW"),
    ("part_count", "Part/Count"),
)


def _metric_items(ev: Event) -> list[tuple[str, Any]]:
    if ev.kind in ("device_birth", "device_death"):
        return [("Device/Class", ev.data["resource_class"]), ("Device/Label", ev.data["label"])]
    table = _STATE_METRICS if ev.kind == "machine_state" else _TELEMETRY_METRICS
    return [(metric, ev.data[key]) for key, metric in table if ev.data.get(key) is not None]


Sink = Callable[[Message], None]


class JsonlSink:
    """One JSON line per message: {"topic", "t", "payload"}. The offline twin of the MQTT stream."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh: TextIO = path.open("w", encoding="utf-8")

    def __call__(self, msg: Message) -> None:
        line = {"topic": msg.topic, "t": msg.t, "payload": msg.payload}
        self._fh.write(json.dumps(line, separators=(",", ":")) + "\n")

    def close(self) -> None:
        self._fh.close()


class MqttSink:
    """Publish each message to an MQTT 3.1.1 broker at QoS 1. paho-mqtt is imported lazily."""

    def __init__(
        self,
        host: str,
        port: int = 1883,
        client_id: str = "machining-cell-twin",
        client: Any = None,
    ):
        if client is None:
            import paho.mqtt.client as mqtt

            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
            client.connect(host, port, keepalive=30)
            client.loop_start()
        self._client = client

    def __call__(self, msg: Message) -> None:
        info = self._client.publish(msg.topic, json.dumps(msg.payload), qos=1)
        if getattr(info, "rc", 0) != 0:
            raise RuntimeError(f"MQTT publish to {msg.topic} failed with rc={info.rc}")

    def close(self) -> None:
        self._client.loop_stop()
        self._client.disconnect()


class Publisher:
    """Engine listener that maps events to messages and fans them out to sinks."""

    def __init__(self, sinks: list[Sink], topics: TopicMap | None = None):
        self.sinks, self.topics = sinks, topics or TopicMap()

    def __call__(self, ev: Event) -> None:
        msg = self.topics.message(ev)
        for sink in self.sinks:
            sink(msg)
