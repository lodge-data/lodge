from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

import backend.modules.ontology.geo.live_vehicle_feed as live_feed
import backend.modules.ontology.observations.positional as positional
from backend.core.tables.duckdb import read_datatable_rows
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def _fix(
    *,
    observed_at: datetime,
    longitude: float,
    vehicle_id: str = "TEST-BUS-1",
) -> live_feed.VehicleObservation:
    return live_feed.VehicleObservation(
        vehicle_id=vehicle_id,
        observed_at=observed_at,
        latitude=41.8781,
        longitude=longitude,
        source="test-feed",
        label="Test bus 1",
        route_id="integration-loop",
        bearing=90,
        status="IN_TRANSIT_TO",
    )


def test_known_vehicle_polls_upsert_without_ontology_rematerialization(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The mechanics moved to observations.positional, shared with every other
    # positional feed, so the call site to count is there now. The behaviour
    # under test is unchanged: materialize once for a new vehicle, and append
    # without rematerializing for one already in the ontology.
    real_materialize = positional.materialize_tabular_ontology_mapping
    materialization_calls = 0

    def counted_materialize(*args, **kwargs):
        nonlocal materialization_calls
        materialization_calls += 1
        return real_materialize(*args, **kwargs)

    monkeypatch.setattr(
        positional,
        "materialize_tabular_ontology_mapping",
        counted_materialize,
    )
    first_at = datetime(2026, 8, 11, 22, 0, tzinfo=timezone.utc)
    first = _fix(observed_at=first_at, longitude=-87.6298)
    second = _fix(observed_at=first_at + timedelta(seconds=10), longitude=-87.6288)

    created = live_feed.ingest_live_vehicle_observations(
        db_session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[first],
    )
    updated = live_feed.ingest_live_vehicle_observations(
        db_session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[second],
    )
    replayed = live_feed.ingest_live_vehicle_observations(
        db_session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[second],
    )

    assert materialization_calls == 1
    assert updated.datatable_id == created.datatable_id == replayed.datatable_id
    assert updated.mapping_id == created.mapping_id == replayed.mapping_id
    assert updated.entity_count == 1
    table = db_session.get(DataTable, created.datatable_id)
    assert table is not None
    assert table.pk_columns == live_feed.LIVE_VEHICLE_FIX_KEY
    rows = read_datatable_rows(db_session, table).rows
    assert len(rows) == 2
    assert {row["observed_at"] for row in rows} == {
        first.observed_at.isoformat(),
        second.observed_at.isoformat(),
    }


def test_new_vehicle_repairs_a_compatible_stale_mapping_schema(
    db_session: Session,
    project: Project,
) -> None:
    observed_at = datetime(2026, 8, 11, 22, 0, tzinfo=timezone.utc)
    created = live_feed.ingest_live_vehicle_observations(
        db_session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[_fix(observed_at=observed_at, longitude=-87.6298)],
    )
    mapping = db_session.get(TabularOntologyMapping, created.mapping_id)
    assert mapping is not None
    mapping.schema_fingerprint = "stale-schema"
    mapping.mapping_config = {
        **mapping.mapping_config,
        "schema_fingerprint": "stale-schema",
    }
    db_session.add(mapping)
    db_session.commit()

    updated = live_feed.ingest_live_vehicle_observations(
        db_session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[
            _fix(
                observed_at=observed_at + timedelta(seconds=10),
                longitude=-87.6288,
                vehicle_id="TEST-BUS-2",
            )
        ],
    )

    db_session.refresh(mapping)
    assert mapping.schema_fingerprint != "stale-schema"
    assert updated.entity_count == 1
