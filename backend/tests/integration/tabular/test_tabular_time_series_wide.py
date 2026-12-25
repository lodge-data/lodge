"""A time-series mapping with hundreds of properties materializes."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
)
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.modules.ontology.tabular_mapping.common import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization import scale_policy
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    MaterializedRowBatchWriter,
)
from backend.modules.ontology.tabular_mapping.materialization.row_loop_timing import (
    PARTS,
    STAGE_PREFIX,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403

_STATS = [f"stat_{index:03d}" for index in range(150)]


def _wide_table(session: Session, project: Project):
    return _datatable(  # noqa: F405
        session,
        project,
        name="Team Game PBP",
        columns=[
            {"name": "team_id", "type": "TEXT"},
            {"name": "game_date", "type": "TEXT"},
            *({"name": stat, "type": "NUMERIC"} for stat in _STATS),
        ],
        pk_columns=["team_id", "game_date"],
        row_count=2,
    )


def _wide_mapping(session: Session, table) -> Any:
    from backend.models.tables.tabular_ontology import TabularOntologyMapping

    config: dict[str, Any] = {
        "entity_type": "basketball_team",
        "display_name": "Basketball Team",
        "identity_columns": ["team_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "time_series",
        "time_series_properties": [
            {
                "property": stat,
                "timestamp_column": "game_date",
                "value_column": stat,
                "value_type": "number",
            }
            for stat in _STATS
        ],
    }
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Team Game PBP mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


@pytest.mark.parametrize("ledger_mode", ["legacy", "bundled"])
def test_wide_time_series_mapping_materializes_with_a_bounded_locator(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    ledger_mode: str,
) -> None:
    """150 time-series properties: refs for each, and a locator that names
    only the contribution's own scalar facts rather than every shadow.

    Bundled mode takes the compiled path; legacy takes the per-row path.
    """

    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode)
    monkeypatch.setattr(scale_policy, "LARGE_MATERIALIZATION_ROWS", 1)
    monkeypatch.setattr(MaterializedRowBatchWriter, "build_time_series_cache", lambda self: None)
    _seed_ontology(  # noqa: F405
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["basketball_team"],
    )
    table = _wide_table(db_session, project)
    _patch_rows(  # noqa: F405
        monkeypatch,
        {
            table.id: [
                {"team_id": "t1", "game_date": "2026-01-05", **{s: 1 for s in _STATS}},
                {"team_id": "t1", "game_date": "2026-01-09", **{s: 2 for s in _STATS}},
            ]
        },
    )
    mapping = _wide_mapping(db_session, table)
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.status == "completed", run.failures
    assert run.failed_row_count == 0
    assert run.entity_count == 1
    telemetry = run.execution_options["stage_timings"]
    stage_names = set(telemetry["seconds"])
    assert stage_names == set(telemetry["calls"])
    wall_only_stages = {STAGE_PREFIX + part for part in PARTS}
    measured_stages = {
        name
        for name in stage_names
        if not name.endswith(".skipped") and name not in wall_only_stages
    }
    assert measured_stages == set(telemetry["cpu_seconds"])
    assert measured_stages == set(telemetry["rss_start_mb"])
    assert measured_stages == set(telemetry["rss_end_mb"])
    assert measured_stages == set(telemetry["rss_peak_mb"])
    assert measured_stages == set(telemetry["db_calls"])
    assert measured_stages == set(telemetry["db_seconds"])
    definitions = db_session.scalars(
        select(EntityTimeSeriesPropertyDefinition).where(
            col(EntityTimeSeriesPropertyDefinition.mapping_id) == mapping.id
        )
    ).all()
    refs = db_session.scalars(
        select(EntityTimeSeriesSourceRef).where(
            col(EntityTimeSeriesSourceRef.mapping_id) == mapping.id
        )
    ).all()
    assert len(definitions) == len(_STATS)
    assert len(refs) == 1
    ref_state = list(
        db_session.execute(
            text(
                "SELECT id, ctid::text, created_at, updated_at, identity_filter_key "
                "FROM entity_timeseries_source_refs WHERE mapping_id=:mapping_id "
                "ORDER BY identity_filter_key"
            ),
            {"mapping_id": mapping.id},
        ).tuples()
    )
    db_session.commit()
    rerun = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert rerun.status == "completed", rerun.failures
    db_session.expire_all()
    assert (
        list(
            db_session.execute(
                text(
                    "SELECT id, ctid::text, created_at, updated_at, identity_filter_key "
                    "FROM entity_timeseries_source_refs WHERE mapping_id=:mapping_id "
                    "ORDER BY identity_filter_key"
                ),
                {"mapping_id": mapping.id},
            ).tuples()
        )
        == ref_state
    )
    entity = db_session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id, col(Entity.archived_at).is_(None)
        )
    ).one()
    # Latest-value shadows are on the entity for facets and filters...
    assert entity.properties["stat_000"] == 2
    # ...but the contribution's output locator names only its own facts.
    assert entity.output_locator == {"properties": ["_tabular", "canonical_name"]}
