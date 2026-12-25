"""Function inputs use dated observations rather than stale scalar shadows."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.ontology.operations.authority import run_effect_scope
from backend.modules.ontology.operations.function_graph_snapshot import graph_snapshot_input
from backend.modules.ontology.operations.input_snapshots import encode_snapshot
from backend.tests.unit.network.test_operation_function_graph_projection import _seed_projected_graph


def _input(session, project, actor):
    study, parameter, _, function = _seed_projected_graph(session, project)
    now = datetime.now(timezone.utc)
    for name, value, offset in [("value", 0.4, -1), ("value", 0.8, 3600), ("live_only", 77, -1)]:
        session.add(
            EntityTimeSeriesObservation(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=parameter.id,
                property_name=name,
                observed_at=now + timedelta(seconds=offset),
                value=value,
                value_type="number",
                deduplication_key=f"{name}-{offset}",
                evidence="Test source measurement",
            )
        )
    session.flush()
    config = {
        "max_hops": 2,
        "timeseries_property_fields": {"engineering_parameter": ["value", "live_only", "missing"]},
    }
    operation = create_operation_type(
        session,
        project=project,
        name="temporal_evaluation",
        display_name="Temporal evaluation",
        target_entity_type="decision_study",
        execution_adapter="function",
        adapter_config={"function_id": str(function.id), "graph_snapshot": config},
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        actor_id=actor.id,
    )
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=study,
        actor_id=actor.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    return study, parameter, run, config


def test_graph_pins_latest_observations_and_ignores_future_points(db_session, project, admin_user):
    study, parameter, run, config = _input(db_session, project, admin_user)
    with run_effect_scope(db_session, run):
        snapshot, encoded, digest = graph_snapshot_input(
            db_session,
            run=run,
            target=study,
            config=config,
        )
    row = next(item for item in snapshot["entities"] if item["id"] == str(parameter.id))
    assert row["properties"]["value"] == 0.4
    assert row["properties"]["live_only"] == 77
    assert row["properties"]["missing"] is None
    assert {item["property_name"] for item in row["timeseries_snapshot"]["values"]} == {
        "value",
        "live_only",
    }
    assert all(item["observed_at"] for item in row["timeseries_snapshot"]["values"])
    assert encode_snapshot(snapshot) == (encoded, digest)
    assert parameter.properties["value"] == 0.1625  # Reading never edits source shadows.


def test_temporal_field_selection_is_per_entity_type(db_session, project, admin_user):
    study, parameter, run, config = _input(db_session, project, admin_user)
    config["timeseries_property_fields"] = {
        "engineering_parameter": ["value"],
        "decision_study": ["live_only"],
    }
    with run_effect_scope(db_session, run):
        snapshot, _, _ = graph_snapshot_input(db_session, run=run, target=study, config=config)
    row = next(item for item in snapshot["entities"] if item["id"] == str(parameter.id))
    assert row["properties"]["value"] == 0.4
    assert {item["property_name"] for item in row["timeseries_snapshot"]["values"]} == {"value"}
