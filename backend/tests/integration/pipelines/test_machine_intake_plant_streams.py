"""Parts, locations, robot actions, operators and agent decisions reach the ontology
through the connector's stream tables and the pipeline's mapping step."""

from __future__ import annotations

import copy
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.projects.projects import Project
from backend.modules.machine_intake.ingest import process_batch
from backend.modules.machine_intake.profiles import machine_cell_profile
from backend.modules.machine_intake.sources import SourceContext
from backend.modules.ontology.timeseries.service import read_entity_timeseries
from backend.tests.integration.pipelines.machine_intake_helpers import (
    LiveWindows,
    deliveries,
    make_connector,
    recorded_stream,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]

START = datetime(2026, 3, 1, tzinfo=timezone.utc)
END = datetime(2026, 3, 4, tzinfo=timezone.utc)
BASE = 1772431200000


def _entities(session: Session, project: Project, entity_type: str) -> dict[str, Entity]:
    rows = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.entity_type) == entity_type)
        .where(col(Entity.archived_at).is_(None))
    ).all()
    return {row.canonical_name: row for row in rows}


def _state(session: Session, entity: Entity) -> str:
    return session.exec(
        select(OntologyObjectState.state).where(col(OntologyObjectState.entity_id) == entity.id)
    ).one()


def _values(session: Session, project: Project, entity: Entity, name: str) -> list:
    points = read_entity_timeseries(
        session,
        entity=entity,
        property_name=name,
        tenant_id=project.tenant_id,
        start=START,
        end=END,
        limit=10_000,
    ).points
    return [point["value"] for point in points if point["value"] is not None]


def _triples(session: Session, project: Project) -> set[tuple]:
    edges = session.exec(
        select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
    ).all()
    return {(e.from_entity_id, e.relationship_type, e.to_entity_id) for e in edges}


def _event(event_type: str, event_id: str, offset_ms: int, **fields) -> dict:
    return {
        "topic": f"larkspur/plant1/cell1/mes/{event_type}",
        "payload": {
            "eventId": event_id,
            "eventType": event_type,
            "timestampMs": BASE + offset_ms,
            **fields,
        },
    }


def _plant_events() -> list[dict]:
    return [
        _event("work_order.released", "w1", 0, wo="WO-7", qty=2),
        _event("production.cycle_started", "y1", 5, device="VMC1", wo="WO-7", unit="WO-7-001"),
        _event(
            "material.part_moved",
            "p1",
            10,
            unit="WO-7-001",
            wo="WO-7",
            family="bracket",
            source="WIP:mill",
            to="VMC1",
        ),
        _event(
            "cobot.action",
            "c1",
            20,
            device="COBOT1",
            action="load",
            machine="VMC1",
            unit="WO-7-001",
            source="WIP:mill",
            to="VMC1",
            duration_s=8.0,
        ),
        _event("operator.assigned", "o1", 30, device="VMC1", operator="OP-A", activity="run"),
        _event(
            "material.part_moved",
            "p2",
            40,
            unit="WO-7-001",
            wo="WO-7",
            family="bracket",
            source="VMC1",
            to="OUT:VMC1",
        ),
        _event("operator.released", "o2", 50, device="VMC1", operator="OP-A", activity="run"),
        _event(
            "agent.action",
            "a1",
            60,
            actor="planner-1",
            action="move_job",
            args={"wo": "WO-7", "machine": "VMC1"},
            ok=True,
            message="WO-7 moved to VMC1",
            reason="forecast: VMC1 has the shortest queue",
        ),
    ]


def test_every_plant_event_family_is_applied_and_none_is_ignored(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, source, ctx, _ = make_connector(db_session, project)

    result = process_batch(session_factory, ctx, deliveries(_plant_events()))
    LiveWindows(session_factory, ctx).run()

    assert result.count("rejected") == 0
    assert result.count("ignored") == 0
    db_session.refresh(source)
    assert source.messages_ignored == 0

    part = _entities(db_session, project, "part")["WO-7-001"]
    assert _values(db_session, project, part, "location") == ["VMC1", "OUT:VMC1"]
    assert _values(db_session, project, part, "previous_location") == ["WIP:mill", "VMC1"]
    assert _values(db_session, project, part, "work_order") == ["WO-7", "WO-7"]

    operator = _entities(db_session, project, "operator")["OP-A"]
    assert _state(db_session, operator) == "available"
    assert _values(db_session, project, operator, "station") == ["VMC1", "VMC1"]

    robot = _entities(db_session, project, "machine")["COBOT1"]
    assert _values(db_session, project, robot, "last_action") == ["load"]
    assert _values(db_session, project, robot, "served_machine") == ["VMC1"]
    assert _values(db_session, project, robot, "current_part") == ["WO-7-001"]
    assert _values(db_session, project, robot, "action_from") == ["WIP:mill"]
    assert _values(db_session, project, robot, "action_to") == ["VMC1"]
    assert _values(db_session, project, robot, "action_seconds") == [8.0]
    assert _values(db_session, project, robot, "last_event") == ["cobot.action"]

    decision = _entities(db_session, project, "agent_decision")["planner-1: move_job (a1)"]
    assert _state(db_session, decision) == "applied"
    assert _values(db_session, project, decision, "actor") == ["planner-1"]
    assert _values(db_session, project, decision, "target_work_order") == ["WO-7"]
    assert _values(db_session, project, decision, "rationale") == [
        "forecast: VMC1 has the shortest queue"
    ]


def test_a_cobot_action_creates_no_entity_of_its_own(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, _source, ctx, _ = make_connector(db_session, project)

    process_batch(session_factory, ctx, deliveries(_plant_events()))
    LiveWindows(session_factory, ctx).run()

    assert _entities(db_session, project, "robot_action") == {}


def test_a_machine_is_never_also_a_location(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, _source, ctx, _ = make_connector(db_session, project)

    process_batch(session_factory, ctx, deliveries(_plant_events()))
    LiveWindows(session_factory, ctx).run()

    machines = set(_entities(db_session, project, "machine"))
    locations = set(_entities(db_session, project, "location"))
    assert "VMC1" in machines
    assert locations == {"WIP:mill", "OUT:VMC1"}
    assert not machines & locations


def test_edges_target_the_machine_for_a_station_and_the_location_otherwise(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, _source, ctx, _ = make_connector(db_session, project)
    process_batch(session_factory, ctx, deliveries(_plant_events()))
    LiveWindows(session_factory, ctx).run()

    part = _entities(db_session, project, "part")["WO-7-001"].id
    order = _entities(db_session, project, "work_order")["WO-7"].id
    locations = {k: v.id for k, v in _entities(db_session, project, "location").items()}
    machines = {k: v.id for k, v in _entities(db_session, project, "machine").items()}
    operator = _entities(db_session, project, "operator")["OP-A"].id
    decision = _entities(db_session, project, "agent_decision")["planner-1: move_job (a1)"].id
    triples = _triples(db_session, project)

    assert (part, "part_of_work_order", order) in triples
    assert (part, "moved_to_station", machines["VMC1"]) in triples
    assert (part, "moved_to_station", locations["OUT:VMC1"]) in triples
    assert (part, "moved_from_station", locations["WIP:mill"]) in triples
    assert (part, "moved_from_station", machines["VMC1"]) in triples
    assert (machines["COBOT1"], "served_machine", machines["VMC1"]) in triples
    assert (machines["COBOT1"], "handled_part", part) in triples
    assert (operator, "works_at", machines["VMC1"]) in triples
    assert (decision, "concerns_work_order", order) in triples
    assert (decision, "concerns_machine", machines["VMC1"]) in triples


def test_the_recorded_twin_stream_yields_parts_operators_and_the_decision_trail(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, _source, ctx, _ = make_connector(db_session, project)

    result = process_batch(session_factory, ctx, deliveries(recorded_stream()))
    LiveWindows(session_factory, ctx).run()

    assert result.count("ignored") == 0
    parts = _entities(db_session, project, "part")
    assert {"WO-2101-001", "WO-2101-002"} <= set(parts)
    locations = set(_entities(db_session, project, "location"))
    assert {"SUPPLIER", "RACK_RAW"} <= locations
    assert not locations & set(_entities(db_session, project, "machine"))
    assert _state(db_session, _entities(db_session, project, "operator")["OP-A"]) == "working"
    decisions = _entities(db_session, project, "agent_decision")
    assert len(decisions) == 1
    [decision] = decisions.values()
    order = _entities(db_session, project, "work_order")["WO-2102"]
    assert (decision.id, "concerns_work_order", order.id) in _triples(db_session, project)


def test_a_connector_whose_mapping_gains_streams_applies_earlier_messages_from_the_ledger(
    db_session: Session, session_factory, project: Project
) -> None:
    legacy = copy.deepcopy(machine_cell_profile())
    legacy["streams"] = legacy["streams"][:3]
    machines = legacy["streams"][0]
    machines["selectors"][1]["event_types"].remove("cobot.action")
    machines["relationships"] = machines["relationships"][:1]
    connector, endpoint, ctx, _ = make_connector(
        db_session, project, "Legacy gateway", config={"mapping": legacy}
    )
    windows = LiveWindows(session_factory, ctx)
    before = process_batch(session_factory, ctx, deliveries(_plant_events()))
    windows.run()
    assert before.count("ignored") == 6
    assert _entities(db_session, project, "part") == {}

    machines_before = windows.tables(db_session)["machines"].row_count
    connector.config_json = {"mapping": machine_cell_profile()}
    db_session.add(connector)
    db_session.commit()
    widened = LiveWindows(session_factory, SourceContext.of(endpoint, connector))
    widened.reset_cursor()
    widened.run()

    # Streams that already had these messages get nothing twice; the machines
    # stream gains only the robot action its old selector ignored.
    from backend.core.tables.storage.tiered_read import read_rows

    machines = widened.tables(db_session)["machines"]
    db_session.refresh(machines)
    rows = read_rows(db_session, machines).rows
    keys = [(row["entity_key"], row["source_message_key"]) for row in rows]
    assert len(keys) == len(set(keys)) == machines_before + 1

    assert set(_entities(db_session, project, "part")) == {"WO-7-001"}
    assert set(_entities(db_session, project, "agent_decision")) == {"planner-1: move_job (a1)"}
    robot = _entities(db_session, project, "machine")["COBOT1"]
    assert _values(db_session, project, robot, "last_event") == ["cobot.action"]
    assert "VMC1" not in _entities(db_session, project, "location")


def test_redelivering_plant_events_changes_nothing(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, _source, ctx, _ = make_connector(db_session, project)
    windows = LiveWindows(session_factory, ctx)
    events = _plant_events()
    process_batch(session_factory, ctx, deliveries(events))
    windows.run()
    edges_before = len(_triples(db_session, project))

    again = process_batch(session_factory, ctx, deliveries(events))
    read_again = windows.run()

    assert again.count("duplicate") == len(events)
    assert read_again == 0
    assert len(_triples(db_session, project)) == edges_before
