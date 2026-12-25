"""A SQL transform on a live pipeline reads only new rows and appends its result.

The on-camera case: derive ``speed_pct`` and ``bearing_hot`` from live machine
readings, then map the new columns onto the machine's dated time series.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlmodel import Session, col, select

from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.storage.tiered_read import read_rows
from backend.core.tables.transactions import commit_append
from backend.core.transforms.execution.sql import execute_sql_transform
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.apply_mapping_runtime import apply_tables
from backend.modules.managed_pipelines.runtime.transform_incremental import (
    commit_incremental,
    incremental_requested,
    plan_incremental,
)
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.ontology.entity_types.crud import create_type_definition
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping
from backend.modules.ontology.timeseries.service import read_entity_timeseries
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.unit.misc.sql_executor_test_helpers import seed_transform

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("native_scratch_for_small_tests", "redis_client"),
]

START = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)
SQL = (
    "SELECT entity_key, entity_name, observed_at, speed_m_min, "
    "speed_m_min / target_speed_m_min * 100 AS speed_pct, "
    "bearing_temperature_c >= 75 AS bearing_hot FROM machines"
)


def _readings(start: int, count: int) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "entity_key": "SLITTER1",
                "entity_name": "SLITTER1",
                "observed_at": START + timedelta(seconds=index),
                "speed_m_min": 90.0 + index,
                "target_speed_m_min": 120.0,
                "bearing_temperature_c": 70.0 + index * 2,
            }
            for index in range(start, start + count)
        ]
    )


@pytest.fixture(autouse=True)
def _project_tenant(project: Project):
    """Pipeline workers run under the run's tenant; so does every step here."""

    from backend.core.middleware.tenant_context import tenant_scope

    with tenant_scope(project.tenant_id):
        yield


@pytest.fixture
def readings(db_session: Session, project: Project, monkeypatch, tmp_path) -> DataTable:
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Gateway: Machine readings",
        df=_readings(0, 3),
        source_filename="machine-telemetry:test:machines",
    )
    db_session.commit()
    db_session.refresh(table)
    return table


def _append(session: Session, table: DataTable, frame: pd.DataFrame) -> None:
    commit_append(
        session,
        datatable_id=table.id,
        df=frame,
        schema_snapshot=list(table.columns or []),
        idempotency_key=str(uuid.uuid4()),
        enqueue_compaction=False,
    )
    session.commit()
    session.refresh(table)


def _window(session: Session, project: Project, transform) -> int:
    session.refresh(transform)
    inputs = list(transform.inputs or [])
    plan = plan_incremental(session, project=project, transform=transform, inputs=inputs)
    if plan.new_row_count:
        execute_sql_transform(session, transform, incremental=plan.inputs)
    commit_incremental(session, transform=transform, plan=plan)
    session.commit()
    return plan.new_row_count


def _output(session: Session, transform) -> list[dict]:
    session.refresh(transform)
    table = session.get(DataTable, transform.output_asset_id)
    assert table is not None
    session.refresh(table)
    return sorted(read_rows(session, table).rows, key=lambda row: row["observed_at"])


def test_each_window_transforms_only_new_rows_and_appends_the_result(
    db_session: Session, project: Project, readings: DataTable
) -> None:
    transform = seed_transform(
        db_session,
        project,
        display_name="Machine readings with speed",
        source_code=SQL,
        inputs=[{"name": "machines", "kind": "datatable", "id": str(readings.id)}],
    )

    assert _window(db_session, project, transform) == 3
    _append(db_session, readings, _readings(3, 2))
    assert _window(db_session, project, transform) == 2
    assert _window(db_session, project, transform) == 0

    rows = _output(db_session, transform)
    assert len(rows) == 5
    assert [round(row["speed_pct"], 2) for row in rows] == [75.0, 75.83, 76.67, 77.5, 78.33]
    assert [bool(row["bearing_hot"]) for row in rows] == [False, False, False, True, True]


def test_a_retried_window_appends_nothing_twice(
    db_session: Session, project: Project, readings: DataTable
) -> None:
    transform = seed_transform(
        db_session,
        project,
        display_name="Machine readings with speed",
        source_code=SQL,
        inputs=[{"name": "machines", "kind": "datatable", "id": str(readings.id)}],
    )
    _window(db_session, project, transform)
    _append(db_session, readings, _readings(3, 2))
    plan = plan_incremental(
        db_session, project=project, transform=transform, inputs=list(transform.inputs or [])
    )

    execute_sql_transform(db_session, transform, incremental=plan.inputs)
    db_session.commit()
    execute_sql_transform(db_session, transform, incremental=plan.inputs)
    db_session.commit()

    assert len(_output(db_session, transform)) == 5


def test_only_append_only_inputs_run_incrementally_by_default(
    db_session: Session, project: Project, readings: DataTable
) -> None:
    """A live source's stream table appends; a table any other writer upserts does not."""

    from backend.core.connectors.security.crypto import encrypt_credentials
    from backend.models.connectors.configs import ConnectorConfig

    class Run:
        trigger_reason = "stream"

    inputs = [{"name": "machines", "kind": "datatable", "id": str(readings.id)}]

    def requested(config: dict, run: object) -> bool:
        return incremental_requested(
            db_session,
            config=config,
            run=run,
            project=project,
            inputs=inputs,  # type: ignore[arg-type]
        )

    assert requested({}, Run()) is False
    assert requested({"incremental": True}, Run()) is True
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="machine_telemetry",
        display_name="Gateway",
        credentials_encrypted=encrypt_credentials({}),
        config_json={},
        status="active",
    )
    db_session.add(connector)
    db_session.flush()
    readings.connector_config_id = connector.id
    db_session.add(readings)
    db_session.commit()
    assert requested({}, Run()) is True
    assert requested({"incremental": False}, Run()) is False
    assert requested({}, None) is False


def test_the_mapping_step_binds_derived_columns_to_the_machines_time_series(
    db_session: Session, project: Project, readings: DataTable, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization import scratch_reservations

    reserve = scratch_reservations.reserve_scratch

    def reserve_small_snapshot(parent, *, scratch, **_limits):
        return reserve(
            parent, scratch=scratch, desired_bytes=128 * 1024**2,
            minimum_bytes=64 * 1024**2, free_reserve_bytes=64 * 1024**2,
        )

    monkeypatch.setattr(scratch_reservations, "reserve_scratch", reserve_small_snapshot)
    transform = seed_transform(
        db_session,
        project,
        display_name="Machine readings with speed",
        source_code=SQL,
        inputs=[{"name": "machines", "kind": "datatable", "id": str(readings.id)}],
    )
    _window(db_session, project, transform)
    output = db_session.get(DataTable, transform.output_asset_id)
    assert output is not None
    create_type_definition(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="machine",
        display_name="Machine",
        properties=[
            {"name": "speed_pct", "type": "number", "temporal": False},
            {"name": "bearing_hot", "type": "boolean", "temporal": False},
        ],
    )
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
                    "property": name,
                    "timestamp_column": "observed_at",
                    "value_column": name,
                    "value_type": value_type,
                    "shadow": "latest",
                }
                for name, value_type in (("speed_pct", "number"), ("bearing_hot", "boolean"))
            ],
        },
        title="Machine speed mapping",
        proposed_by="test",
    )
    db_session.commit()

    with branch_worker_scope(db_session):
        apply_tables(db_session, project=project, tables=[output], actor_id=None)
    db_session.commit()
    _append(db_session, readings, _readings(3, 2))
    _window(db_session, project, transform)
    db_session.refresh(output)
    with branch_worker_scope(db_session):
        second = apply_tables(db_session, project=project, tables=[output], actor_id=None)
    db_session.commit()

    assert second.applied[0].rows_applied == 2
    slitter = db_session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.entity_type) == "machine")
    ).one()
    points = read_entity_timeseries(
        db_session,
        entity=slitter,
        property_name="speed_pct",
        tenant_id=project.tenant_id,
        # A day either side: DuckDB writes transform timestamps in the host's zone.
        start=START - timedelta(days=1),
        end=START + timedelta(days=1),
        limit=100,
    ).points
    assert [round(point["value"], 2) for point in points] == [75.0, 75.83, 76.67, 77.5, 78.33]


def test_sql_snapshot_and_lineage_roll_back_together(
    db_session: Session, project: Project, readings: DataTable
) -> None:
    transform = seed_transform(
        db_session,
        project,
        display_name="Atomic SQL output",
        source_code=SQL,
        inputs=[{"name": "machines", "kind": "datatable", "id": str(readings.id)}],
    )
    result = execute_sql_transform(db_session, transform)
    output_id = result.output_datatable_id
    assert db_session.get(DataTable, output_id) is not None

    db_session.rollback()
    assert db_session.get(DataTable, output_id) is None
    db_session.refresh(transform)
    assert transform.output_asset_id is None
