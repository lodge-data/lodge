"""A successor mapping keeps the entities it took over from its predecessor.

World Monitor, 2026-09-19: a row-per-entity weather mapping was superseded by
an hourly time-series mapping over the same table and identity. The successor's
first run reused the predecessor's 28 entities; its next forced rebuild then
archived all 28 as "predecessor orphans", because the orphan scan only counted
a contribution stamped by the current *run* and an unchanged row keeps the stamp
of the run that last changed it.
"""

# ruff: noqa: F403,F405
from __future__ import annotations

import pytest

import backend.modules.ontology.timeseries.cache_normalized as cache_normalized
from backend.core.runtime import Claimed, complete_run
from backend.modules.ontology.projection.async_runs import (
    RUN_KIND,
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403
from backend.tests.support.pipeline_actors import pipeline_actor_scope as pipeline_actor_scope

pytestmark = pytest.mark.usefixtures("pipeline_actor_scope")


def _rows(*observed: str) -> list[dict[str, object]]:
    return [
        {"lat": "41.35", "lon": "140.375", "observed_at": at, "wind": str(10 + index)}
        for index, at in enumerate(observed)
    ]


def _successor_run(db_session, project, mapping, table, *, force_rebuild: bool):
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        force_rebuild=force_rebuild,
    )
    db_session.commit()
    if run.status == "completed":
        return run
    claimed = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claimed, Claimed)
    db_session.commit()
    terminal = MaterializationTerminalState()
    executed = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        existing_run=run,
        deferred_terminal_state=terminal,
    )
    status, error = terminal.require()
    assert error is None
    complete_run(db_session, RUN_KIND, run.id, lease_token=claimed.lease_token, status=status)
    db_session.commit()
    db_session.refresh(executed)
    return executed


def test_forced_rebuild_keeps_entities_taken_over_from_a_superseded_mapping(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The series cache reads Parquet the fake row stream does not write.
    monkeypatch.setattr(cache_normalized, "rebuild_normalized_cache", lambda *args, **kwargs: None)
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["weather_observation"],
    )
    table = _datatable(
        db_session,
        project,
        name="Chokepoint weather",
        columns=_columns("lat", "lon", "observed_at", "wind"),
        pk_columns=["lat", "lon", "observed_at"],
        row_count=1,
    )
    per_row = {
        "entity_type": "weather_observation",
        "display_name": "Weather Observation",
        "identity_columns": ["lat", "lon"],
        "name_column": "observed_at",
        "property_mappings": [
            {"property": "wind", "column": "wind", "type": "number"},
        ],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
    }
    predecessor = approve_tabular_ontology_proposal(
        db_session,
        proposal=_proposal(db_session, table, per_row),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    _patch_rows(monkeypatch, {table.id: _rows("2026-09-19T08:15")})
    first = materialize_tabular_ontology_mapping(
        db_session,
        mapping=predecessor,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert first.status == "completed"
    (entity,) = _entities(db_session, project)
    entity_id = entity.id

    series = {
        **per_row,
        "name_column": None,
        "property_mappings": [],
        "aggregation": "time_series",
        "time_series_properties": [
            {
                "property": "wind",
                "timestamp_column": "observed_at",
                "value_column": "wind",
                "value_type": "number",
            }
        ],
    }
    successor = approve_tabular_ontology_proposal(
        db_session,
        proposal=_proposal(db_session, table, series),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.refresh(predecessor)
    assert predecessor.status == "superseded"

    _patch_rows(monkeypatch, {table.id: _rows("2026-09-19T08:15", "2026-09-19T15:45")})
    taken_over = _successor_run(db_session, project, successor, table, force_rebuild=False)
    assert taken_over.status == "completed"
    assert taken_over.entity_count == 1
    db_session.expire_all()
    (entity,) = _entities(db_session, project)
    assert entity.id == entity_id
    assert entity.archived_at is None

    rebuilt = _successor_run(db_session, project, successor, table, force_rebuild=True)
    assert rebuilt.status == "completed"
    assert rebuilt.entity_count == 1
    db_session.expire_all()
    (entity,) = _entities(db_session, project)
    assert entity.id == entity_id
    assert entity.archived_at is None, (
        "the forced rebuild archived the entity it had just materialized"
    )

    again = _successor_run(db_session, project, successor, table, force_rebuild=False)
    assert again.status == "completed"
    db_session.expire_all()
    (entity,) = _entities(db_session, project)
    assert entity.archived_at is None
