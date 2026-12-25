"""A recorded machining-cell stream: received, read into stream tables, mapped into the ontology."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.connectors.machine_intake import MachineIntakeSource, MachineRawEnvelope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.machine_intake.ingest import process_batch
from backend.modules.ontology.timeseries.service import read_entity_timeseries
from backend.tests.integration.pipelines.machine_intake_helpers import (
    LiveWindows,
    deliveries,
    make_connector,
    recorded_stream,
)
from backend.tests.support.pipeline_actors import as_pipeline_worker

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]

START = datetime(2026, 3, 1, tzinfo=timezone.utc)
END = datetime(2026, 3, 4, tzinfo=timezone.utc)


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


def _series(session: Session, project: Project, entity: Entity, name: str) -> list[dict]:
    """Reported values only: a message that omits a metric reads as a null point."""

    points = read_entity_timeseries(
        session,
        entity=entity,
        property_name=name,
        tenant_id=project.tenant_id,
        start=START,
        end=END,
        limit=10_000,
    ).points
    return [point for point in points if point["value"] is not None]


def test_recorded_cell_stream_lands_machines_work_orders_and_inspections(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, source, ctx, _token = make_connector(db_session, project)
    windows = LiveWindows(session_factory, ctx)
    records = recorded_stream()
    breakdown = next(
        i for i, r in enumerate(records) if r["topic"].endswith("mes/machine.breakdown")
    )

    first = process_batch(session_factory, ctx, deliveries(records[: breakdown + 1]))
    assert first.count("rejected") == 0
    windows.run()

    machines = _entities(db_session, project, "machine")
    assert set(machines) == {"SAW1", "VMC1", "VMC2", "LATHE1", "DEBURR1", "CMM1", "PACK1", "COBOT1"}
    assert _state(db_session, machines["VMC2"]) == "down"

    rest = process_batch(session_factory, ctx, deliveries(records[breakdown + 1 :]))
    assert rest.count("rejected") == 0
    windows.run()
    machines = _entities(db_session, project, "machine")
    # The stream ends with every device's death certificate.
    assert {_state(db_session, machine) for machine in machines.values()} == {"offline"}

    load = _series(db_session, project, machines["VMC1"], "spindle_load_pct")
    assert load and all(isinstance(point["value"], float) for point in load)
    execution = [p["value"] for p in _series(db_session, project, machines["VMC2"], "execution")]
    assert "DOWN" in execution and "RUN" in execution

    work_orders = _entities(db_session, project, "work_order")
    assert set(work_orders) == {"WO-2101", "WO-2102", "WO-2103"}
    assert _state(db_session, work_orders["WO-2101"]) == "in_progress"
    quantity = _series(db_session, project, work_orders["WO-2101"], "quantity")
    assert [p["value"] for p in quantity][-1] == 20

    inspections = _entities(db_session, project, "inspection")
    assert set(inspections) == {"WO-2101-001#1", "WO-2101-002#1"}
    assert _state(db_session, inspections["WO-2101-001#1"]) == "passed"

    refreshed = db_session.get(MachineIntakeSource, source.id)
    assert refreshed is not None
    assert refreshed.messages_received == len(records)
    assert refreshed.messages_rejected == 0
    assert refreshed.messages_ignored == 0, refreshed.rejection_counts
    assert refreshed.last_error is None


def _event(event_type: str, event_id: str, timestamp_ms: int, **fields) -> dict:
    return {
        "topic": f"larkspur/plant1/cell1/mes/{event_type}",
        "payload": {
            "eventId": event_id,
            "eventType": event_type,
            "timestampMs": timestamp_ms,
            **fields,
        },
    }


def test_a_completed_work_order_finishes_its_lifecycle_and_records_typed_outcomes(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, _source, ctx, _token = make_connector(db_session, project)
    windows = LiveWindows(session_factory, ctx)
    base = 1772431200000
    events = [
        _event("work_order.released", "e1", base, wo="WO-9", qty=4, customer="Acme"),
        _event("work_order.started", "e2", base + 1000, wo="WO-9", machine="CNC-7"),
        _event(
            "work_order.completed",
            "e3",
            base + 2000,
            wo="WO-9",
            shipped=3,
            scrapped=1,
            reworked=0,
            on_time=False,
            lateness_s=120.5,
        ),
        # Reported late, out of order: the lifecycle must not move backwards.
        _event("work_order.released", "e0", base - 5000, wo="WO-9", qty=4),
    ]

    first = process_batch(session_factory, ctx, deliveries(events[:3]))
    windows.run()
    late = process_batch(session_factory, ctx, deliveries(events[3:]))
    windows.run()

    assert first.count("rejected") == late.count("rejected") == 0
    order = _entities(db_session, project, "work_order")["WO-9"]
    assert _state(db_session, order) == "completed"
    assert [p["value"] for p in _series(db_session, project, order, "on_time")] == [False]
    assert [p["value"] for p in _series(db_session, project, order, "lateness_seconds")] == [120.5]
    assert [p["value"] for p in _series(db_session, project, order, "scrapped")] == [1.0]
    assert [p["value"] for p in _series(db_session, project, order, "customer")] == ["Acme"]


def test_edges_connect_work_orders_machines_and_inspections(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, _source, ctx, _token = make_connector(db_session, project)
    process_batch(session_factory, ctx, deliveries(recorded_stream()))
    LiveWindows(session_factory, ctx).run()

    machines = _entities(db_session, project, "machine")
    work_orders = _entities(db_session, project, "work_order")
    inspections = _entities(db_session, project, "inspection")
    edges = db_session.exec(
        select(EntityRelationship).where(col(EntityRelationship.project_id) == project.id)
    ).all()
    triples = {(e.from_entity_id, e.relationship_type, e.to_entity_id) for e in edges}
    assert (
        work_orders["WO-2101"].id,
        "assigned_to",
        machines["SAW1"].id,
    ) in triples
    assert (
        inspections["WO-2101-001#1"].id,
        "inspects",
        work_orders["WO-2101"].id,
    ) in triples
    assert (
        inspections["WO-2101-001#1"].id,
        "produced_on",
        machines["VMC1"].id,
    ) in triples
    assert (machines["SAW1"].id, "worked_on", work_orders["WO-2101"].id) in triples


def test_redelivery_changes_nothing(db_session: Session, session_factory, project: Project) -> None:
    _connector, source, ctx, _token = make_connector(db_session, project)
    windows = LiveWindows(session_factory, ctx)
    records = recorded_stream()
    process_batch(session_factory, ctx, deliveries(records))
    windows.run()
    entities_before = db_session.exec(
        select(func.count()).select_from(Entity).where(col(Entity.project_id) == project.id)
    ).one()
    edges_before = db_session.exec(
        select(func.count())
        .select_from(EntityRelationship)
        .where(col(EntityRelationship.project_id) == project.id)
    ).one()

    again = process_batch(session_factory, ctx, deliveries(records))

    assert again.count("duplicate") == len(records)
    assert windows.run() == 0
    assert (
        db_session.exec(
            select(func.count()).select_from(Entity).where(col(Entity.project_id) == project.id)
        ).one()
        == entities_before
    )
    assert (
        db_session.exec(
            select(func.count())
            .select_from(EntityRelationship)
            .where(col(EntityRelationship.project_id) == project.id)
        ).one()
        == edges_before
    )
    stored = db_session.exec(
        select(func.count())
        .select_from(MachineRawEnvelope)
        .where(col(MachineRawEnvelope.source_id) == source.id)
    ).one()
    assert stored == len(records)


def test_receiving_alone_writes_no_tables_and_no_entities(
    db_session: Session, session_factory, project: Project
) -> None:
    connector, _source, ctx, _token = make_connector(db_session, project)

    result = process_batch(session_factory, ctx, deliveries(recorded_stream()))

    assert result.count("accepted") > 0
    tables = db_session.exec(
        select(func.count())
        .select_from(DataTable)
        .where(col(DataTable.connector_config_id) == connector.id)
    ).one()
    entities = db_session.exec(
        select(func.count()).select_from(Entity).where(col(Entity.project_id) == project.id)
    ).one()
    assert (tables, entities) == (0, 0)


def test_stream_tables_hold_one_typed_column_per_field_and_the_receipt_time(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, _source, ctx, _token = make_connector(db_session, project)
    windows = LiveWindows(session_factory, ctx)
    process_batch(session_factory, ctx, deliveries(recorded_stream()))
    windows.run()

    machines = windows.tables(db_session)["machines"]
    columns = {column["name"]: column["type"] for column in machines.columns or []}
    for name in ("entity_key", "entity_name", "observed_at", "received_at", "source_message_key"):
        assert name in columns
    assert {"spindle_load_pct", "execution"} <= set(columns)
    assert machines.source_path == f"machine-telemetry:{ctx.connector_id}:machines"


def test_each_window_maps_only_the_rows_that_arrived_since_the_last_one(
    db_session: Session, session_factory, project: Project
) -> None:
    _connector, _source, ctx, _token = make_connector(db_session, project)
    windows = LiveWindows(session_factory, ctx)
    records = recorded_stream()
    process_batch(session_factory, ctx, deliveries(records[:40]))
    first = windows.run()
    process_batch(session_factory, ctx, deliveries(records[40:60]))
    second = windows.run()

    assert (first, second) == (40, 20)
    assert windows.run() == 0


def test_a_derived_table_joins_its_rows_onto_the_streams_machines(
    db_session: Session, session_factory, project: Project, monkeypatch, tmp_path
) -> None:
    """The on-camera transform: a column derived from the machine stream is mapped
    onto the machines the stream made, through the key the stream declares."""

    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.transforms.execution.sql import execute_sql_transform
    from backend.models.tables.tabular_ontology import TabularOntologyMapping
    from backend.modules.managed_pipelines.apply_mapping_runtime import apply_tables
    from backend.modules.managed_pipelines.runtime.transform_incremental import (
        commit_incremental,
        plan_incremental,
    )
    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping
    from backend.tests.unit.misc.sql_executor_test_helpers import seed_transform

    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)
    _connector, _source, ctx, _token = make_connector(db_session, project)
    process_batch(session_factory, ctx, deliveries(recorded_stream()))
    windows = LiveWindows(session_factory, ctx)
    windows.run()
    machines_before = _entities(db_session, project, "machine")
    machines = windows.tables(db_session)["machines"]
    stream_mapping = db_session.exec(
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.datatable_id) == machines.id)
        .where(col(TabularOntologyMapping.status) == "active")
    ).one()

    with tenant_scope(project.tenant_id):
        transform = seed_transform(
            db_session,
            project,
            display_name="Machine load doubled",
            source_code=(
                "SELECT entity_key, entity_name, observed_at, spindle_load_pct * 2 AS load_doubled "
                "FROM machines WHERE spindle_load_pct IS NOT NULL"
            ),
            inputs=[{"name": "machines", "kind": "datatable", "id": str(machines.id)}],
        )
        plan = plan_incremental(
            db_session, project=project, transform=transform, inputs=list(transform.inputs)
        )
        execute_sql_transform(db_session, transform, incremental=plan.inputs)
        commit_incremental(db_session, transform=transform, plan=plan)
        db_session.commit()
        db_session.refresh(transform)
        output = db_session.get(DataTable, transform.output_asset_id)
        assert output is not None
        create_manual_tabular_mapping(
            db_session,
            datatable=output,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=None,
            mapping_config={
                "entity_type": "machine",
                "display_name": "Machine",
                "aggregation": "time_series",
                "identity_columns": ["entity_key"],
                "name_column": "entity_name",
                "property_mappings": [],
                "relationship_mappings": [],
                "time_series_properties": [
                    {
                        "property": "load_doubled",
                        "timestamp_column": "observed_at",
                        "value_column": "load_doubled",
                        "value_type": "number",
                        "shadow": "latest",
                    }
                ],
                "identity_resolution": stream_mapping.mapping_config["identity_resolution"],
            },
            title="Machine load doubled",
            proposed_by="test",
        )
        db_session.commit()
        as_pipeline_worker(apply_tables)(
            db_session, project=project, tables=[output], actor_id=None
        )
        db_session.commit()

    machines_after = _entities(db_session, project, "machine")
    assert {name: entity.id for name, entity in machines_after.items()} == {
        name: entity.id for name, entity in machines_before.items()
    }
    assert len(machines_after) == len(machines_before)
    vmc = machines_before["VMC1"]
    doubled = _series(db_session, project, vmc, "load_doubled")
    loads = _series(db_session, project, vmc, "spindle_load_pct")
    assert doubled and [point["value"] for point in doubled] == [
        point["value"] * 2 for point in loads
    ]


def test_adoption_declares_the_entity_key_on_mappings_made_before_it(
    db_session: Session, session_factory, project: Project
) -> None:
    from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
    from backend.models.tables.tabular_ontology import TabularOntologyMapping
    from backend.modules.machine_intake.adoption import adopt_identity_claims

    _connector, _source, ctx, _token = make_connector(db_session, project)
    process_batch(session_factory, ctx, deliveries(recorded_stream()[:40]))
    windows = LiveWindows(session_factory, ctx)
    windows.run()
    machines = windows.tables(db_session)["machines"]
    mapping = db_session.exec(
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.datatable_id) == machines.id)
        .where(col(TabularOntologyMapping.status) == "active")
    ).one()
    # As migrated from the standalone intake path: no identity declaration, no claims.
    config = dict(mapping.mapping_config)
    config.pop("identity_resolution")
    mapping.mapping_config = config
    db_session.add(mapping)
    db_session.exec(
        EntityIdentifierClaim.__table__.delete().where(  # type: ignore[attr-defined]
            EntityIdentifierClaim.project_id == project.id
        )
    )
    db_session.commit()

    assert mapping.id in adopt_identity_claims(session_factory)
    assert adopt_identity_claims(session_factory) == []

    db_session.refresh(mapping)
    claims = db_session.exec(
        select(EntityIdentifierClaim.entity_id)
        .where(col(EntityIdentifierClaim.project_id) == project.id)
        .where(col(EntityIdentifierClaim.namespace_name) == "machine_telemetry_machine")
        .where(col(EntityIdentifierClaim.revoked_at).is_(None))
    ).all()
    assert mapping.mapping_config["identity_resolution"]["identifier_claims"][0]["column"] == (
        "entity_key"
    )
    machines_made = _entities(db_session, project, "machine").values()
    assert set(claims) == {entity.id for entity in machines_made}
