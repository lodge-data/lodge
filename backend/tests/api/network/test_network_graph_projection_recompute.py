"""API coverage for network graph projection recompute requests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.network.projections import NETWORK_GRAPH_PROJECTION_ASSET_KEY
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ops.tasks.system.asset_graph_sensors import (
    run_scheduled_asset_graph_sensors,
)
from backend.models.access.users import User
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph import dispatch_sensor_triggered_assets, has_partition_key
from backend.modules.asset_graph.assets.network_graph_projection import (
    NETWORK_GRAPH_PROJECTION_PARTITION_SPEC,
    WRITE_DEBOUNCE,
    enqueue_network_projection_recompute,
)
from backend.modules.permissions.role_lookup import role_id_for_key

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_branch_projection_retry_is_dispatched_after_commit(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatched: list[tuple[str | None, str | None]] = []

    def capture_drain(
        *, limit: int = 10, project_branch_id: str | None = None, delay_ms: int = 0
    ) -> None:
        del limit, delay_ms
        from backend.core.ontology.branch_scope import current_project_branch_id

        selected = current_project_branch_id()
        dispatched.append((project_branch_id, str(selected) if selected is not None else None))

    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        capture_drain,
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="network-projection-retry",
    )
    db_session.add(branch)
    db_session.commit()

    with project_branch_scope(branch.id):
        enqueue_network_projection_recompute(
            db_session,
            project=project,
            source="materialize_ontology_records",
        )
        assert dispatched == []
        db_session.commit()

    assert dispatched == [(None, str(branch.id))]
    with project_branch_scope(branch.id):
        execution = db_session.exec(
            select(AssetGraphExecution).where(
                col(AssetGraphExecution.asset_key) == NETWORK_GRAPH_PROJECTION_ASSET_KEY,
                col(AssetGraphExecution.partition_key) == str(project.id),
            )
        ).one()
    assert execution.status == AssetGraphExecutionStatus.QUEUED
    assert execution.source == "materialize_ontology_records"


def test_branch_recompute_does_not_coalesce_with_queued_main_execution(
    db_session: Session,
    project: Project,
) -> None:
    main_execution = enqueue_network_projection_recompute(
        db_session,
        project=project,
        source="main-write",
    )
    db_session.commit()
    main_execution_id = main_execution.id

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="isolated-recompute",
    )
    db_session.add(branch)
    db_session.commit()

    with project_branch_scope(branch.id):
        branch_execution = enqueue_network_projection_recompute(
            db_session,
            project=project,
            source="branch-write",
        )
        db_session.commit()
        branch_execution_id = branch_execution.id

    assert branch_execution_id != main_execution_id
    all_executions = db_session.exec(
        select(AssetGraphExecution)
        .where(col(AssetGraphExecution.id).in_([main_execution_id, branch_execution_id]))
        .execution_options(include_all_project_branches=True)
    ).all()
    by_id = {row.id: row for row in all_executions}
    assert by_id[main_execution_id].project_branch_id is None
    assert by_id[main_execution_id].source == "main-write"
    assert by_id[branch_execution_id].project_branch_id == branch.id
    assert by_id[branch_execution_id].source == "branch-write"


def test_scheduler_recovers_branch_projection_without_mutating_main(
    db_session: Session,
    project: Project,
) -> None:
    main_entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Main entity",
    )
    db_session.add(main_entity)
    db_session.commit()
    enqueue_network_projection_recompute(
        db_session,
        project=project,
        source="test_main_projection",
    )
    # A write-driven refresh waits out its debounce window before it is due.
    dispatch_sensor_triggered_assets(
        db_session, now=datetime.now(timezone.utc) + WRITE_DEBOUNCE + timedelta(seconds=1)
    )
    db_session.commit()
    main_projection = db_session.exec(
        select(NetworkGraphProjection).where(
            NetworkGraphProjection.project_id == project.id,
            col(NetworkGraphProjection.project_branch_id).is_(None),
        )
    ).one()
    main_snapshot = (
        main_projection.graph_signature,
        main_projection.node_count,
        main_projection.edge_count,
        main_projection.updated_at,
    )

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="recover-network-projection",
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        db_session.add(
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="person",
                canonical_name="Branch entity",
            )
        )
        db_session.commit()
        execution = enqueue_network_projection_recompute(
            db_session,
            project=project,
            source="materialize_ontology_records",
        )
        # The scheduler reads the wall clock: let the debounce window elapse.
        execution.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db_session.add(execution)
        db_session.commit()
        execution_id = execution.id

    run_scheduled_asset_graph_sensors(db_session)
    db_session.expire_all()
    with project_branch_scope(branch.id):
        recovered = db_session.get(AssetGraphExecution, execution_id)
        branch_projection = db_session.exec(
            select(NetworkGraphProjection).where(
                NetworkGraphProjection.project_id == project.id,
                NetworkGraphProjection.project_branch_id == branch.id,
            )
        ).one()
    assert recovered is not None
    assert recovered.status == AssetGraphExecutionStatus.SUCCEEDED
    assert branch_projection.id != main_projection.id

    unchanged_main = db_session.exec(
        select(NetworkGraphProjection)
        .where(NetworkGraphProjection.id == main_projection.id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert (
        unchanged_main.graph_signature,
        unchanged_main.node_count,
        unchanged_main.edge_count,
        unchanged_main.updated_at,
    ) == main_snapshot


def test_recompute_projection_queues_and_scheduler_materializes(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=3,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Lovelace Lab",
        mention_count=2,
    )
    db_session.add(source)
    db_session.add(target)
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="works_at",
            properties={},
        )
    )
    db_session.commit()

    before = datetime.now(timezone.utc)
    response = admin_client.post(f"/api/network/graph/projection/recompute?project_id={project.id}")
    assert response.status_code == 202, response.text
    body = response.json()

    execution = body["graph_projection"]["execution"]
    assert body["graph_projection"]["status"] == "missing"
    assert execution["status"] == AssetGraphExecutionStatus.QUEUED
    assert execution["source"] == "manual_network_workspace"
    assert datetime.fromisoformat(execution["next_attempt_at"]) <= before + timedelta(seconds=5)
    assert has_partition_key(db_session, NETWORK_GRAPH_PROJECTION_PARTITION_SPEC, str(project.id))

    dispatch_sensor_triggered_assets(
        db_session,
        now=datetime.now(timezone.utc) + timedelta(seconds=1),
    )
    db_session.commit()

    row = db_session.exec(
        select(AssetGraphExecution).where(
            col(AssetGraphExecution.asset_key) == NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            col(AssetGraphExecution.partition_key) == str(project.id),
        )
    ).one()
    assert row.status == AssetGraphExecutionStatus.SUCCEEDED

    graph = admin_client.get(f"/api/network/graph?project_id={project.id}")
    assert graph.status_code == 200, graph.text
    assert graph.json()["meta"]["graph_projection"]["status"] == "fresh"


def test_recompute_projection_requires_editor(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.commit()

    response = user_client.post(f"/api/network/graph/projection/recompute?project_id={project.id}")
    assert response.status_code == 404
