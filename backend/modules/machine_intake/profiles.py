"""Default interpretation for a Sparkplug machine-tool cell with a JSON MES feed.

The profile reads the conventional metric names a CNC gateway publishes
(``Execution``, ``Spindle/LoadPct``, ``Part/Count``) and MES events named
``<domain>.<event>`` on ``<enterprise>/<site>/<area>/mes/<event type>``. It is
a starting document: a source stores its own copy, and an operator edits that
copy to match a plant's metric names and event vocabulary.
"""

from __future__ import annotations

from typing import Any

MES_TOPIC = "+/+/+/mes/#"


def _field(column: str, *sources: str, type: str = "string", **extra: Any) -> dict[str, Any]:
    return {"column": column, "sources": list(sources), "type": type, **extra}


def _machine_stream() -> dict[str, Any]:
    events = [
        "production.cycle_started",
        "production.cycle_completed",
        "production.setup_started",
        "production.setup_completed",
        "machine.breakdown",
        "machine.repaired",
        "machine.tool_changed",
        "maintenance.scheduled",
        "maintenance.started",
        "maintenance.completed",
        # A robot's actions are recorded on the robot's own machine entity.
        "cobot.action",
    ]
    return {
        "name": "machines",
        "entity_type": "machine",
        "display_name": "Machine",
        "description": "A machine tool or work cell resource reporting state and telemetry.",
        "identity": "{device}",
        "selectors": [
            {"kind": "sparkplug", "verbs": ["DBIRTH", "DDATA", "DDEATH"]},
            {"kind": "json", "topic": MES_TOPIC, "event_types": events},
        ],
        "fields": [
            _field("execution", "metric:Execution", verb_values={"DDEATH": "OFFLINE"}),
            _field("execution_reason", "metric:Execution/Reason"),
            _field("current_work_order", "metric:Job/WorkOrder", "json:wo"),
            _field("current_part", "metric:Job/Part", "json:unit"),
            _field("operator", "metric:Operator"),
            _field("spindle_load_pct", "metric:Spindle/LoadPct", type="number"),
            _field("spindle_rpm", "metric:Spindle/RPM", type="number"),
            _field("tool_number", "metric:Tool/Number", "json:tool_no", type="number"),
            _field("tool_wear_pct", "metric:Tool/WearPct", type="number"),
            _field("power_kw", "metric:Power/kW", type="number"),
            _field("part_count", "metric:Part/Count", "json:part_count", type="number"),
            _field("device_class", "metric:Device/Class"),
            _field("device_label", "metric:Device/Label"),
            _field("last_event", "ctx:event_type"),
            _field("cycle_seconds", "json:cycle_s", type="number"),
            _field("downtime_seconds", "json:downtime_s", type="number"),
            _field("breakdown_cause", "json:cause"),
            # What a robot or loader just did, as time series on that machine: the history of
            # actions is the history of these fields, with no entity per action.
            _field("last_action", "json:action"),
            _field("served_machine", "json:machine"),
            _field("action_from", "json:source"),
            _field("action_to", "json:to"),
            _field("action_seconds", "json:duration_s", type="number"),
        ],
        "state": {
            "field": "execution",
            "initial": "unknown",
            "states": [
                {"name": "unknown", "display_name": "Unknown", "color": "#64748b"},
                {"name": "running", "display_name": "Running", "color": "#16a34a"},
                {"name": "idle", "display_name": "Idle", "color": "#ca8a04"},
                {"name": "setup", "display_name": "Setup", "color": "#2563eb"},
                {"name": "down", "display_name": "Down", "color": "#dc2626"},
                {"name": "offline", "display_name": "Offline", "color": "#475569"},
            ],
            "map": {
                "RUN": "running",
                "IDLE": "idle",
                "SETUP": "setup",
                "DOWN": "down",
                "OFFLINE": "offline",
            },
            "context_fields": ["execution_reason", "current_work_order"],
        },
        "relationships": [
            {
                "relationship_type": "worked_on",
                "display_name": "Worked on",
                "field": "current_work_order",
                "target_stream": "work_orders",
            },
            {
                "relationship_type": "served_machine",
                "display_name": "Served machine",
                "field": "served_machine",
                "target_stream": "machines",
            },
            {
                "relationship_type": "handled_part",
                "display_name": "Handled part",
                "field": "current_part",
                "target_stream": "parts",
            },
        ],
        "icon": "cog",
        "color": "#0ea5e9",
    }


def _work_order_stream() -> dict[str, Any]:
    events = [
        "work_order.released",
        "work_order.material_received",
        "work_order.started",
        "work_order.operation_completed",
        "work_order.completed",
        "work_order.late",
        "work_order.priority_changed",
    ]
    return {
        "name": "work_orders",
        "entity_type": "work_order",
        "display_name": "Work order",
        "description": "A manufacturing order moving through the shop, driven by MES events.",
        "identity": "{wo}",
        "selectors": [{"kind": "json", "topic": MES_TOPIC, "event_types": events}],
        "fields": [
            _field("status", "ctx:event_type"),
            _field("part_family", "json:family"),
            _field("part_description", "json:label"),
            _field("part_number", "json:part_no"),
            _field("customer", "json:customer"),
            _field("quantity", "json:qty", type="number"),
            _field("due_at", "json:due"),
            _field("priority", "json:priority", type="number"),
            _field("assigned_machine", "json:machine"),
            _field("operation", "json:op"),
            _field("shipped", "json:shipped", type="number"),
            _field("scrapped", "json:scrapped", type="number"),
            _field("reworked", "json:reworked", type="number"),
            _field("on_time", "json:on_time", type="boolean"),
            _field("lateness_seconds", "json:lateness_s", type="number"),
        ],
        "state": {
            "field": "status",
            "initial": "planned",
            "states": [
                {"name": "planned", "display_name": "Planned", "color": "#64748b"},
                {"name": "released", "display_name": "Released", "color": "#2563eb"},
                {"name": "material_ready", "display_name": "Material ready", "color": "#0891b2"},
                {"name": "in_progress", "display_name": "In progress", "color": "#16a34a"},
                {
                    "name": "completed",
                    "display_name": "Completed",
                    "color": "#475569",
                    "terminal": True,
                },
            ],
            "map": {
                "work_order.released": "released",
                "work_order.material_received": "material_ready",
                "work_order.started": "in_progress",
                "work_order.completed": "completed",
            },
            "context_fields": ["assigned_machine"],
        },
        "relationships": [
            {
                "relationship_type": "assigned_to",
                "display_name": "Assigned to",
                "field": "assigned_machine",
                "target_stream": "machines",
            }
        ],
        "icon": "clipboard-list",
        "color": "#f59e0b",
    }


def _inspection_stream() -> dict[str, Any]:
    return {
        "name": "inspections",
        "entity_type": "inspection",
        "display_name": "Inspection",
        "description": "One measurement attempt on one part, reported by quality systems.",
        "identity": "{unit}#{attempt}",
        "selectors": [
            {"kind": "json", "topic": MES_TOPIC, "event_types": ["quality.inspection_result"]}
        ],
        "fields": [
            _field("work_order", "json:wo"),
            _field("part_unit", "json:unit"),
            _field("attempt", "json:attempt", type="number"),
            _field("result", "json:result"),
            _field("disposition", "json:disposition"),
            _field("feature", "json:feature"),
            _field("nominal_mm", "json:nominal_mm", type="number"),
            _field("measured_mm", "json:measured_mm", type="number"),
            _field("deviation_mm", "json:deviation_mm", type="number"),
            _field("tolerance_mm", "json:tolerance_mm", type="number"),
            _field("tool_wear_pct", "json:tool_wear_pct", type="number"),
            _field("origin_machine", "json:origin_machine"),
            _field("inspected_on", "json:device"),
        ],
        "state": {
            "field": "result",
            "initial": "pending",
            "states": [
                {"name": "pending", "display_name": "Pending", "color": "#64748b"},
                {"name": "passed", "display_name": "Passed", "color": "#16a34a"},
                {"name": "failed", "display_name": "Failed", "color": "#dc2626"},
            ],
            "map": {"PASS": "passed", "FAIL": "failed"},
            "context_fields": ["disposition", "feature"],
        },
        "relationships": [
            {
                "relationship_type": "inspects",
                "display_name": "Inspects",
                "field": "work_order",
                "target_stream": "work_orders",
            },
            {
                "relationship_type": "measured_on",
                "display_name": "Measured on",
                "field": "inspected_on",
                "target_stream": "machines",
            },
            {
                "relationship_type": "produced_on",
                "display_name": "Produced on",
                "field": "origin_machine",
                "target_stream": "machines",
            },
        ],
        "icon": "ruler",
        "color": "#a855f7",
    }


def _part_stream() -> dict[str, Any]:
    return {
        "name": "parts",
        "entity_type": "part",
        "display_name": "Part",
        "description": (
            "One serialized part moving through the plant. Its location is a time series, "
            "so work in progress by station is a query on the current location."
        ),
        "identity": "{unit}",
        "selectors": [{"kind": "json", "topic": MES_TOPIC, "event_types": ["material.part_moved"]}],
        "fields": [
            _field("work_order", "json:wo"),
            _field("part_family", "json:family"),
            _field("location", "json:to"),
            _field("previous_location", "json:source"),
        ],
        "relationships": [
            {
                "relationship_type": "part_of_work_order",
                "display_name": "Part of work order",
                "field": "work_order",
                "target_stream": "work_orders",
            },
            {
                "relationship_type": "moved_to_station",
                "display_name": "Moved to",
                "field": "location",
                "target_stream": "machines",
                "fallback_streams": ["locations"],
            },
            {
                "relationship_type": "moved_from_station",
                "display_name": "Moved from",
                "field": "previous_location",
                "target_stream": "machines",
                "fallback_streams": ["locations"],
            },
        ],
        "icon": "package",
        "color": "#14b8a6",
    }


def _location_stream() -> dict[str, Any]:
    return {
        "name": "locations",
        "entity_type": "location",
        "display_name": "Location",
        "description": (
            "A place that is not a machine where parts wait or pass: a rack, a staging area, "
            "a shipping dock, a supplier. Created when a part first arrives or leaves. A "
            "machine is never also a location."
        ),
        "identity": "{to}",
        "extra_identities": ["{source}"],
        "defer_identity_to": ["machines"],
        "selectors": [{"kind": "json", "topic": MES_TOPIC, "event_types": ["material.part_moved"]}],
        "fields": [
            _field("last_part_moved", "json:unit"),
            _field("last_work_order", "json:wo"),
        ],
        "icon": "map-pin",
        "color": "#64748b",
    }


def _operator_stream() -> dict[str, Any]:
    return {
        "name": "operators",
        "entity_type": "operator",
        "display_name": "Operator",
        "description": "A person working at the cell, with the station and activity they are on.",
        "identity": "{operator}",
        "selectors": [
            {
                "kind": "json",
                "topic": MES_TOPIC,
                "event_types": ["operator.assigned", "operator.released"],
            }
        ],
        "fields": [
            _field("assignment", "ctx:event_type"),
            _field("station", "json:device"),
            _field("activity", "json:activity"),
        ],
        "state": {
            "field": "assignment",
            "initial": "available",
            "states": [
                {"name": "available", "display_name": "Available", "color": "#64748b"},
                {"name": "working", "display_name": "Working", "color": "#16a34a"},
            ],
            "map": {"operator.assigned": "working", "operator.released": "available"},
            "context_fields": ["station", "activity"],
        },
        "relationships": [
            {
                "relationship_type": "works_at",
                "display_name": "Works at",
                "field": "station",
                "target_stream": "machines",
            }
        ],
        "icon": "user",
        "color": "#8b5cf6",
    }


def _agent_decision_stream() -> dict[str, Any]:
    return {
        "name": "agent_decisions",
        "entity_type": "agent_decision",
        "display_name": "Agent decision",
        "description": (
            "One action an automated planner or agent took on the plant: who took it, "
            "what it targeted, whether it applied, and the rationale it gave."
        ),
        "identity": "{event_id}",
        "name_template": "{actor}: {action} ({event_id})",
        "selectors": [{"kind": "json", "topic": MES_TOPIC, "event_types": ["agent.action"]}],
        "fields": [
            _field("actor", "json:actor"),
            _field("action", "json:action"),
            _field("outcome", "json:ok"),
            _field("target_work_order", "json:args.wo"),
            _field("target_machine", "json:args.machine"),
            _field("target_queue", "json:args.queue"),
            _field("arguments", "json:args"),
            _field("result_message", "json:message"),
            _field("rationale", "json:reason"),
        ],
        "state": {
            "field": "outcome",
            "initial": "proposed",
            "states": [
                {"name": "proposed", "display_name": "Proposed", "color": "#64748b"},
                {"name": "applied", "display_name": "Applied", "color": "#16a34a"},
                {"name": "refused", "display_name": "Refused", "color": "#dc2626"},
            ],
            "map": {"true": "applied", "false": "refused"},
            "context_fields": ["action", "rationale"],
        },
        "relationships": [
            {
                "relationship_type": "concerns_work_order",
                "display_name": "Concerns work order",
                "field": "target_work_order",
                "target_stream": "work_orders",
            },
            {
                "relationship_type": "concerns_machine",
                "display_name": "Concerns machine",
                "field": "target_machine",
                "target_stream": "machines",
            },
        ],
        "icon": "sparkles",
        "color": "#ec4899",
    }


def machine_cell_profile() -> dict[str, Any]:
    """The mapping document a new source starts from."""

    return {
        "version": 1,
        "allowed_groups": [],
        "streams": [
            _machine_stream(),
            _work_order_stream(),
            _inspection_stream(),
            _part_stream(),
            _location_stream(),
            _operator_stream(),
            _agent_decision_stream(),
        ],
    }


__all__ = ["MES_TOPIC", "machine_cell_profile"]
