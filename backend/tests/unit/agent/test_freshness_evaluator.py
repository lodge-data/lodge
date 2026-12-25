"""Unit tests for the managed-pipeline freshness evaluator.

Builds a definition per scenario, seeds the relevant source tables
(ConnectorConfig.last_sync_at, AssetMaterialization.emitted_at, etc.),
and asserts that ``evaluate_pipeline_freshness`` resolves the right
"last data at" for each node and rolls up the right pipeline status.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
    ManagedPipelineRun,
    ManagedPipelineRunStatus,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition
from backend.modules.managed_pipelines.freshness import (
    FreshnessStatus,
    evaluate_pipeline_freshness,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.tests.unit.agent.freshness_evaluator_helpers import (
    connector_pipeline,
    make_connector,
    make_datatable,
    seed_asset_materialization,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def test_returns_unknown_when_no_data_exists(
    db_session: Session, project: Project, admin_user: User
) -> None:
    connector = make_connector(db_session, project, last_sync_at=None)
    definition = connector_pipeline(db_session, project, admin_user, connector)

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition)

    assert snapshot.status is FreshnessStatus.UNKNOWN
    assert snapshot.nodes[0].status is FreshnessStatus.UNKNOWN
    assert snapshot.nodes[0].last_data_at is None
    assert snapshot.nodes[0].age_seconds is None


def test_returns_fresh_when_within_warn_window(
    db_session: Session, project: Project, admin_user: User
) -> None:
    now = datetime.now(timezone.utc)
    connector = make_connector(db_session, project, last_sync_at=now - timedelta(minutes=5))
    definition = connector_pipeline(
        db_session,
        project,
        admin_user,
        connector,
        freshness_policy={"warn_after_minutes": 30, "fail_after_minutes": 120},
    )

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.status is FreshnessStatus.FRESH
    assert snapshot.nodes[0].status is FreshnessStatus.FRESH
    assert snapshot.nodes[0].age_seconds is not None
    assert 290 <= snapshot.nodes[0].age_seconds <= 310


def test_returns_stale_when_past_warn(
    db_session: Session, project: Project, admin_user: User
) -> None:
    now = datetime.now(timezone.utc)
    connector = make_connector(db_session, project, last_sync_at=now - timedelta(minutes=45))
    definition = connector_pipeline(
        db_session,
        project,
        admin_user,
        connector,
        freshness_policy={"warn_after_minutes": 30, "fail_after_minutes": 120},
    )

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.status is FreshnessStatus.STALE
    assert snapshot.nodes[0].status is FreshnessStatus.STALE


def test_returns_failed_when_past_fail(
    db_session: Session, project: Project, admin_user: User
) -> None:
    now = datetime.now(timezone.utc)
    connector = make_connector(db_session, project, last_sync_at=now - timedelta(hours=4))
    definition = connector_pipeline(
        db_session,
        project,
        admin_user,
        connector,
        freshness_policy={"warn_after_minutes": 30, "fail_after_minutes": 120},
    )

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.status is FreshnessStatus.FAILED
    assert snapshot.nodes[0].status is FreshnessStatus.FAILED


def test_failed_run_overrides_per_node_freshness(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """A FAILED most-recent pipeline run rolls up to FAILED even when
    every per-node timestamp would otherwise be FRESH."""
    now = datetime.now(timezone.utc)
    connector = make_connector(db_session, project, last_sync_at=now - timedelta(minutes=2))
    definition = connector_pipeline(
        db_session,
        project,
        admin_user,
        connector,
        freshness_policy={"warn_after_minutes": 60, "fail_after_minutes": 240},
    )
    failed_run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=definition.active_version,
        run_key=f"failed:{uuid.uuid4().hex[:8]}",
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.FAILED.value,
        terminal_error_summary="Connector sync failed: HTTPStatusError (auth_revoked)",
    )
    db_session.add(failed_run)
    db_session.commit()

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.status is FreshnessStatus.FAILED
    # per-node still reflects the underlying source freshness
    assert snapshot.nodes[0].status is FreshnessStatus.FRESH
    # The dashboard needs the failed-run reason to explain why a
    # FAILED rollup happens alongside FRESH per-node statuses.
    assert snapshot.latest_run_error == ("Connector sync failed: HTTPStatusError (auth_revoked)")


def test_failed_run_with_null_summary_gets_fallback_message(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """A FAILED run whose ``terminal_error_summary`` is NULL still
    gets a non-null ``latest_run_error`` so the dashboard never shows
    a FAILED rollup with no explanation. Locks in the contract:
    ``latest_run_error`` non-null iff latest run failed."""
    now = datetime.now(timezone.utc)
    connector = make_connector(db_session, project, last_sync_at=now - timedelta(minutes=2))
    definition = connector_pipeline(
        db_session,
        project,
        admin_user,
        connector,
        freshness_policy={"warn_after_minutes": 60, "fail_after_minutes": 240},
    )
    failed_run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=definition.active_version,
        run_key=f"failed:{uuid.uuid4().hex[:8]}",
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.FAILED.value,
        terminal_error_summary=None,
    )
    db_session.add(failed_run)
    db_session.commit()

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.status is FreshnessStatus.FAILED
    assert snapshot.latest_run_error is not None
    assert "Run failed" in snapshot.latest_run_error


def test_latest_run_error_is_none_when_latest_run_succeeded(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """When the latest run is not FAILED, latest_run_error must be None
    even if older runs failed -- the dashboard only explains the
    *current* rollup, not historical failures."""
    now = datetime.now(timezone.utc)
    connector = make_connector(db_session, project, last_sync_at=now - timedelta(minutes=2))
    definition = connector_pipeline(
        db_session,
        project,
        admin_user,
        connector,
        freshness_policy={"warn_after_minutes": 60, "fail_after_minutes": 240},
    )
    older_failed = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=definition.active_version,
        run_key=f"failed:{uuid.uuid4().hex[:8]}",
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.FAILED.value,
        terminal_error_summary="old failure that should be hidden",
        created_at=now - timedelta(minutes=30),
    )
    newer_succeeded = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        definition_version=definition.active_version,
        run_key=f"ok:{uuid.uuid4().hex[:8]}",
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        terminal_error_summary=None,
        created_at=now - timedelta(minutes=1),
    )
    db_session.add(older_failed)
    db_session.add(newer_succeeded)
    db_session.commit()

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.status is FreshnessStatus.FRESH
    assert snapshot.latest_run_error is None


def test_datatable_node_uses_asset_materialization(
    db_session: Session, project: Project, admin_user: User, connector: ConnectorConfig
) -> None:
    """datatable_materialization resolves last_data_at via the most
    recent AssetMaterialization for the targeted datatable. Build a
    two-node pipeline (connector_sync fresh + datatable_materialization
    fresh) and assert the materialization node reads from
    asset_materializations rather than the connector."""
    now = datetime.now(timezone.utc)
    output_table = make_datatable(db_session, project)
    seed_asset_materialization(
        db_session, project, output_table.id, emitted_at=now - timedelta(minutes=10)
    )
    connector.last_sync_at = now - timedelta(minutes=2)
    db_session.add(connector)
    db_session.commit()

    body = ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name=f"datatable freshness {uuid.uuid4().hex[:8]}",
        status="active",
        freshness_policy={"warn_after_minutes": 60, "fail_after_minutes": 240},
        nodes=[
            ManagedPipelineNodeSpec(
                node_key="sync_market",
                node_type="connector_sync",
                display_name="Sync market",
                config={"connector_id": str(connector.id)},
            ),
            ManagedPipelineNodeSpec(
                node_key="materialize_market",
                node_type="datatable_materialization",
                display_name="Materialize market",
                config={"datatable_id": str(output_table.id)},
                dependencies=[{"node_key": "sync_market"}],
            ),
        ],
        triggers=[
            ManagedPipelineTriggerSpec(
                trigger_key="manual",
                trigger_type="manual",
                display_name="Manual",
                config={},
            ),
            ManagedPipelineTriggerSpec(
                trigger_key="after_sync",
                trigger_type="connector_completion",
                display_name="After sync",
                config={"connector_id": str(connector.id)},
            ),
        ],
    )
    definition = create_pipeline_definition(
        db_session, project=project, body=body, actor_id=admin_user.id
    )

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    by_key = {n.node_key: n for n in snapshot.nodes}
    assert by_key["materialize_market"].status is FreshnessStatus.FRESH
    assert by_key["materialize_market"].last_data_at is not None
    # ~10 minutes old (matches the asset materialization, not the connector)
    assert 590 <= (by_key["materialize_market"].age_seconds or 0) <= 610


def test_mixed_unknown_and_fresh_rolls_up_to_stale(
    db_session: Session, project: Project, admin_user: User, connector: ConnectorConfig
) -> None:
    """A pipeline where some nodes have data and others don't is
    DEGRADED -- treated as STALE rather than masked as FRESH."""
    now = datetime.now(timezone.utc)
    output_table = make_datatable(db_session, project)
    # No materialization for the datatable -> UNKNOWN for that node
    connector.last_sync_at = now - timedelta(minutes=2)
    db_session.add(connector)
    db_session.commit()

    body = ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name=f"mixed freshness {uuid.uuid4().hex[:8]}",
        status="active",
        freshness_policy={"warn_after_minutes": 60, "fail_after_minutes": 240},
        nodes=[
            ManagedPipelineNodeSpec(
                node_key="sync_market",
                node_type="connector_sync",
                display_name="Sync",
                config={"connector_id": str(connector.id)},
            ),
            ManagedPipelineNodeSpec(
                node_key="materialize_market",
                node_type="datatable_materialization",
                display_name="Materialize",
                config={"datatable_id": str(output_table.id)},
                dependencies=[{"node_key": "sync_market"}],
            ),
        ],
        triggers=[
            ManagedPipelineTriggerSpec(
                trigger_key="manual",
                trigger_type="manual",
                display_name="Manual",
                config={},
            ),
            ManagedPipelineTriggerSpec(
                trigger_key="after_sync",
                trigger_type="connector_completion",
                display_name="After sync",
                config={"connector_id": str(connector.id)},
            ),
        ],
    )
    definition = create_pipeline_definition(
        db_session, project=project, body=body, actor_id=admin_user.id
    )

    snapshot = evaluate_pipeline_freshness(db_session, definition=definition, now=now)

    assert snapshot.status is FreshnessStatus.STALE
    by_key = {n.node_key: n for n in snapshot.nodes}
    assert by_key["sync_market"].status is FreshnessStatus.FRESH
    assert by_key["materialize_market"].status is FreshnessStatus.UNKNOWN


def test_invalid_freshness_policy_raises(
    db_session: Session, project: Project, admin_user: User
) -> None:
    connector = make_connector(db_session, project, last_sync_at=None)
    definition = connector_pipeline(
        db_session,
        project,
        admin_user,
        connector,
        freshness_policy={"warn_after_minutes": 60, "fail_after_minutes": 30},
    )

    with pytest.raises(ManagedPipelineValidationError, match=">= warn_after_minutes"):
        evaluate_pipeline_freshness(db_session, definition=definition)
