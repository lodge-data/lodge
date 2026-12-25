"""API coverage for blocked and stale network graph projections."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.network.projections import (
    NETWORK_GRAPH_PROJECTION_ASSET_KEY,
    materialize_network_graph_projection,
)
from backend.models.access.users import User
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.network_graph_projection import (
    READER_REQUEUE_AFTER_DEAD_LETTER,
)
from backend.modules.asset_graph.dispatch.execution_lock import execution_dedupe_key
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.geo_seed_helpers import force_worker_window_builds

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_filtered_network_graph_blocks_live_cpu_fallback(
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
    materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    response = admin_client.get(f"/api/network/graph?project_id={project.id}&entity_types=person")
    assert response.status_code == 200, response.text
    body = response.json()

    # Filtered requests serve LIVE from the fresh projection: positions come
    # from the precomputed layout, the filter is applied as SQL over its node
    # set - never a blocked response, never a CPU relayout.
    projection = body["meta"]["graph_projection"]
    assert projection["status"] == "fresh"
    names = {node["label"] for node in body["nodes"]}
    assert names == {"Ada"}
    assert body["edges"] == []  # the counterpart is filtered out with its edge


def test_filtered_network_graph_queues_projection_instead_of_live_window(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=f"Person {index}",
            mention_count=index + 1,
        )
        for index in range(12)
    ]
    db_session.add_all(entities)
    db_session.flush()
    for source_index, source in enumerate(entities):
        for target_index, target in enumerate(entities):
            if source.id == target.id:
                continue
            db_session.add(
                EntityRelationship(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    from_entity_id=source.id,
                    to_entity_id=target.id,
                    relationship_type="connected_to",
                    properties={"rank": source_index * len(entities) + target_index},
                )
            )
    db_session.commit()
    materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    response = admin_client.get(
        f"/api/network/graph?project_id={project.id}&entity_types=person&max_nodes=10&max_edges=2"
    )
    assert response.status_code == 200, response.text
    body = response.json()

    # Live filtered window from the fresh projection: node/edge caps respected,
    # no recompute queued just because a filter is present.
    projection = body["meta"]["graph_projection"]
    assert projection["status"] == "fresh"
    assert body["meta"]["returned_nodes"] == 10
    assert body["meta"]["returned_edges"] <= 2
    assert all(node["entity_type"] == "person" for node in body["nodes"])


def test_stale_network_graph_projection_blocks_live_cpu_fallback(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # This test covers the blocked read response while a refresh is queued.
    # Production dispatch is covered separately; suppress the eager test
    # broker so the queued state remains observable for this request.
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda **_kwargs: None,
    )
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
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Grace",
            mention_count=1,
        )
    )
    projection.layout_algorithm = "superseded_projection_layout"
    db_session.add(projection)
    db_session.commit()

    response = admin_client.get(f"/api/network/graph?project_id={project.id}")
    assert response.status_code == 200, response.text
    body = response.json()

    meta = body["meta"]["graph_projection"]
    assert meta["status"] == "stale"
    assert meta["id"] == str(projection.id)
    assert meta["current_signature"] == meta["signature"]
    assert "stale" in meta["stale_blocked_reason"]
    assert body["meta"]["total_entities"] == projection.node_count
    assert body["meta"]["returned_nodes"] == 0
    assert body["meta"]["graph_window"]["mode"] == "projection_blocked"
    assert body["meta"]["graph_window"]["has_more_edges"] is False
    assert body["nodes"] == []


def test_stale_binary_window_serves_previous_projection_and_queues_refresh(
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
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    projection.metadata_json = {
        **(projection.metadata_json or {}),
        "active_entity_graph_revision_id": "__invalidated__",
    }
    db_session.add(projection)
    db_session.commit()

    response = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}&max_nodes=10&max_edges=20"
    )

    assert response.status_code == 200, response.text
    assert response.headers["X-Lodge-Network-Graph-Projection-Status"] == "stale"
    assert response.headers["X-Lodge-Network-Graph-Pending"] == "1"
    assert response.headers["X-Lodge-Network-Graph-Projection"] == str(projection.id)
    queued = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.asset_key == NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            AssetGraphExecution.partition_key == str(project.id),
        )
    ).one()
    assert queued.status == AssetGraphExecutionStatus.QUEUED


def test_stale_network_stats_blocks_live_cpu_fallback(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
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
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Grace",
            mention_count=1,
        )
    )
    db_session.commit()

    def fail_live_graph(*_args, **_kwargs):
        raise AssertionError("network stats should not build a live graph")

    monkeypatch.setattr("backend.api.network.build_project_graph", fail_live_graph)

    response = admin_client.get(f"/api/network/stats?project_id={project.id}")
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]

    assert detail["message"] == "network stats require a fresh graph projection"
    meta = detail["graph_projection"]
    assert meta["status"] == "stale"
    assert meta["id"] == str(projection.id)
    assert meta["current_signature"] == meta["signature"]
    assert "stale" in meta["stale_blocked_reason"]
    assert meta["queued_recompute"] is True


def test_stale_network_entity_detail_reports_projection_state_without_live_graph(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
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
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Grace",
            mention_count=1,
        )
    )
    db_session.commit()

    def fail_live_graph(*_args, **_kwargs):
        raise AssertionError("entity detail should not build a live graph")

    monkeypatch.setattr("backend.api.network.build_project_graph", fail_live_graph)

    response = admin_client.get(f"/api/network/entity/{source.id}?project_id={project.id}")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["metrics"] == {
        "status": "stale",
        "source": "network_graph_projection",
    }
    meta = body["graph_projection"]
    assert meta["status"] == "stale"
    assert meta["id"] == str(projection.id)
    assert meta["current_signature"] == meta["signature"]
    assert meta["queued_recompute"] is True


def _dead_lettered_execution(project: Project, failed_at: datetime) -> AssetGraphExecution:
    return AssetGraphExecution(
        tenant_id=project.tenant_id,
        asset_key=NETWORK_GRAPH_PROJECTION_ASSET_KEY,
        partition_key=str(project.id),
        dedupe_key=(
            f"{project.tenant_id or 'legacy'}"
            f"\x1f{NETWORK_GRAPH_PROJECTION_ASSET_KEY}\x1f{project.id}"
        ),
        status=AssetGraphExecutionStatus.DEAD_LETTER,
        attempts=3,
        max_attempts=3,
        source="sensor",
        last_error="projection exploded",
        next_attempt_at=failed_at,
        last_finished_at=failed_at,
        dead_lettered_at=failed_at,
    )


def test_network_graph_meta_surfaces_projection_execution(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """A read of a failed projection re-arms its rebuild once the backoff has passed."""
    failed_at = datetime.now(timezone.utc) - READER_REQUEUE_AFTER_DEAD_LETTER - timedelta(minutes=1)
    db_session.add(_dead_lettered_execution(project, failed_at))
    db_session.commit()

    response = admin_client.get(f"/api/network/graph?project_id={project.id}")
    assert response.status_code == 200, response.text

    projection = response.json()["meta"]["graph_projection"]
    assert projection["status"] == "missing"
    assert projection["can_recompute"] is True
    assert projection["queued_recompute"] is True
    assert projection["execution"]["status"] == AssetGraphExecutionStatus.QUEUED


def test_network_graph_meta_reports_a_fresh_failure_without_rearming_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """Within the backoff a read reports the failure; the retry stays the operator's."""
    db_session.add(_dead_lettered_execution(project, datetime.now(timezone.utc)))
    db_session.commit()

    response = admin_client.get(f"/api/network/graph?project_id={project.id}")
    assert response.status_code == 200, response.text

    projection = response.json()["meta"]["graph_projection"]
    assert projection["status"] == "missing"
    assert projection["can_recompute"] is True
    assert projection["queued_recompute"] is False
    assert projection["execution"]["status"] == AssetGraphExecutionStatus.DEAD_LETTER


def test_network_graph_meta_hides_projection_error_from_viewers(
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
    db_session.add(
        AssetGraphExecution(
            tenant_id=project.tenant_id,
            asset_key=NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            partition_key=str(project.id),
            dedupe_key=execution_dedupe_key(
                NETWORK_GRAPH_PROJECTION_ASSET_KEY, str(project.id), project.tenant_id
            ),
            status=AssetGraphExecutionStatus.DEAD_LETTER,
            attempts=3,
            max_attempts=3,
            source="sensor",
            last_error="internal stack detail",
            next_attempt_at=datetime.now(timezone.utc),
            dead_lettered_at=datetime.now(timezone.utc),
        )
    )
    db_session.commit()

    response = user_client.get(f"/api/network/graph?project_id={project.id}")
    assert response.status_code == 200, response.text

    projection = response.json()["meta"]["graph_projection"]
    assert projection["can_recompute"] is False
    assert projection["execution"]["status"] == AssetGraphExecutionStatus.DEAD_LETTER
    assert "last_error" not in projection["execution"]


def _seed_minimal_graph(db_session: Session, project: Project) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Grace",
        mention_count=3,
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Hopper Lab",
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


def _invalidate_projection(db_session: Session, projection) -> None:
    projection.metadata_json = {
        **(projection.metadata_json or {}),
        "active_entity_graph_revision_id": "__invalidated__",
    }
    db_session.add(projection)
    db_session.commit()


def test_stale_full_artifact_serves_instantly_with_stale_headers(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """A stale-but-existing full artifact is served, never rebuilt in-request.

    This is the zero-downtime contract for the network pane: the projection
    rebuild happens ONLY on the worker; the request path serves the bytes it
    has and advertises staleness so the client polls.
    """
    _seed_minimal_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    # Build the full artifact once while fresh (the ordinary first view).
    fresh = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert fresh.status_code == 200, fresh.text

    _invalidate_projection(db_session, projection)

    response = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert response.status_code == 200, response.text
    assert response.headers["X-Lodge-Network-Graph-Projection-Status"] == "stale"
    assert response.headers["X-Lodge-Network-Graph-Pending"] == "1"
    assert response.content == fresh.content
    queued = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.asset_key == NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            AssetGraphExecution.partition_key == str(project.id),
        )
    ).one()
    assert queued.status == AssetGraphExecutionStatus.QUEUED


def test_stale_projection_without_artifact_prepares_instead_of_building(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """No servable artifact for the requested shape -> 202 with THE message.

    The message must be the exact string the frontend's poll loop matches;
    anything else renders as a hard error with no retry.
    """
    _seed_minimal_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    # Simulate a format bump/unpacked shape: stale revision AND no artifact
    # metadata at all.
    projection.metadata_json = {"active_entity_graph_revision_id": "__invalidated__"}
    db_session.add(projection)
    db_session.commit()

    response = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert response.status_code == 202, response.text
    assert response.json()["message"] == "network binary graph projection is being prepared"


def test_read_only_viewer_on_stale_projection_queues_the_recompute(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    """Recompute is cache maintenance: a viewer's read must queue it.

    Before this contract, only writers enqueued -- a read-only viewer polled
    a stale artifact forever with nothing queued to refresh it.
    """
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    _seed_minimal_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    _invalidate_projection(db_session, projection)

    response = user_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert response.status_code in (200, 202), response.text
    queued = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.asset_key == NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            AssetGraphExecution.partition_key == str(project.id),
        )
    ).one()
    assert queued.status == AssetGraphExecutionStatus.QUEUED


def test_geo_preparing_message_matches_frontend_contract(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The geo 202 must carry THE message the frontend polls on, and wake a worker.

    A geo-specific wording here previously rendered as a hard error with no
    retry in the network pane. A queued build that sent no broker message left
    the zero-scaled worker fleet asleep and the pane polling that 202 forever.
    """
    drains: list[dict[str, object]] = []
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda **kwargs: drains.append(kwargs),
    )
    force_worker_window_builds(monkeypatch)
    _seed_minimal_graph(db_session, project)
    materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    drains.clear()

    response = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}"
        "&space=lnglat&max_nodes=10&min_x=-10&min_y=-10&max_x=10&max_y=10"
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["message"] == "network binary graph projection is being prepared"
    # The fresh projection names the viewport build it queued, so the pane can
    # say "building" rather than "nothing loaded".
    assert body["graph_projection"]["status"] == "fresh"
    assert body["graph_projection"]["artifact_request"]["status"] == "queued"
    assert len(drains) == 1
    queued = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.asset_key == "network_graph_binary_artifact",
            AssetGraphExecution.partition_key == body["graph_projection"]["artifact_request"]["id"],
        )
    ).one()
    assert queued.status == AssetGraphExecutionStatus.QUEUED


def test_stale_full_artifact_conditional_get_carries_stale_headers(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """A 304 against a stale artifact still advertises staleness.

    The client's cached copy is byte-valid, but it must keep polling — the
    replay would otherwise present stale data as fresh forever.
    """
    _seed_minimal_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    fresh = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert fresh.status_code == 200, fresh.text
    etag = fresh.headers["ETag"]

    _invalidate_projection(db_session, projection)

    response = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}",
        headers={"If-None-Match": etag},
    )
    assert response.status_code == 304, response.text
    assert response.headers["X-Lodge-Network-Graph-Projection-Status"] == "stale"


def test_reader_poll_requeues_after_a_cancelled_recompute(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cancelled run is an operator's decision about that run, not about the
    rebuild: once it is old enough, the next stale read queues it again. A
    branch whose only run had been cancelled once was otherwise stale forever,
    with a pane spinning."""
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda **kwargs: None,
    )
    _seed_minimal_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    _invalidate_projection(db_session, projection)
    db_session.add(
        AssetGraphExecution(
            tenant_id=project.tenant_id,
            asset_key=NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            partition_key=str(project.id),
            dedupe_key=execution_dedupe_key(
                NETWORK_GRAPH_PROJECTION_ASSET_KEY, str(project.id), project.tenant_id
            ),
            status=AssetGraphExecutionStatus.CANCELLED,
            attempts=1,
            max_attempts=3,
            source="manual_network_workspace",
            last_error="cancelled by operator",
            next_attempt_at=datetime.now(timezone.utc),
            cancel_requested_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert response.status_code == 200, response.text  # stale artifact still serves

    executions = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.asset_key == NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            AssetGraphExecution.partition_key == str(project.id),
        )
    ).all()
    assert [execution.status for execution in executions] == [AssetGraphExecutionStatus.QUEUED]


def test_reader_poll_respects_a_fresh_cancel(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An operator who just cancelled a rebuild must not have it re-armed by
    the next poll of any open pane."""
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda **kwargs: None,
    )
    _seed_minimal_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    _invalidate_projection(db_session, projection)
    db_session.add(
        AssetGraphExecution(
            tenant_id=project.tenant_id,
            asset_key=NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            partition_key=str(project.id),
            dedupe_key=execution_dedupe_key(
                NETWORK_GRAPH_PROJECTION_ASSET_KEY, str(project.id), project.tenant_id
            ),
            status=AssetGraphExecutionStatus.CANCELLED,
            attempts=1,
            max_attempts=3,
            source="manual_network_workspace",
            last_error="cancelled by operator",
            next_attempt_at=datetime.now(timezone.utc),
            cancel_requested_at=datetime.now(timezone.utc),
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert response.status_code == 200, response.text

    executions = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.asset_key == NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            AssetGraphExecution.partition_key == str(project.id),
        )
    ).all()
    assert [execution.status for execution in executions] == [AssetGraphExecutionStatus.CANCELLED]


def test_reader_poll_does_not_resurrect_dead_lettered_recompute(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """A stale read must not re-arm a rebuild that just dead-lettered.

    One open viewer pane polling a project whose rebuild deterministically
    fails would otherwise burn a worker slot per poll.
    """
    _seed_minimal_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    fresh = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert fresh.status_code == 200, fresh.text
    _invalidate_projection(db_session, projection)
    db_session.add(
        AssetGraphExecution(
            tenant_id=project.tenant_id,
            asset_key=NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            partition_key=str(project.id),
            dedupe_key=execution_dedupe_key(
                NETWORK_GRAPH_PROJECTION_ASSET_KEY, str(project.id), project.tenant_id
            ),
            status=AssetGraphExecutionStatus.DEAD_LETTER,
            attempts=3,
            max_attempts=3,
            source="sensor",
            last_error="deterministic failure",
            next_attempt_at=datetime.now(timezone.utc),
            dead_lettered_at=datetime.now(timezone.utc),
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert response.status_code == 200, response.text  # stale artifact still serves

    executions = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.asset_key == NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            AssetGraphExecution.partition_key == str(project.id),
        )
    ).all()
    assert len(executions) == 1
    assert executions[0].status == AssetGraphExecutionStatus.DEAD_LETTER


def test_reader_poll_revives_a_dead_letter_after_the_backoff(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """A failed projection recovers on its own once the backoff has passed.

    Without this a stale or failed projection stayed failed until the next
    write, however long a viewer kept the pane open.
    """
    _seed_minimal_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    fresh = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert fresh.status_code == 200, fresh.text
    _invalidate_projection(db_session, projection)
    failed_at = datetime.now(timezone.utc) - READER_REQUEUE_AFTER_DEAD_LETTER - timedelta(minutes=1)
    db_session.add(
        AssetGraphExecution(
            tenant_id=project.tenant_id,
            asset_key=NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            partition_key=str(project.id),
            dedupe_key=execution_dedupe_key(
                NETWORK_GRAPH_PROJECTION_ASSET_KEY, str(project.id), project.tenant_id
            ),
            status=AssetGraphExecutionStatus.DEAD_LETTER,
            attempts=3,
            max_attempts=3,
            source="sensor",
            last_error="deterministic failure",
            next_attempt_at=failed_at,
            last_finished_at=failed_at,
            dead_lettered_at=failed_at,
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    assert response.status_code == 200, response.text  # stale artifact still serves

    executions = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.asset_key == NETWORK_GRAPH_PROJECTION_ASSET_KEY,
            AssetGraphExecution.partition_key == str(project.id),
        )
    ).all()
    assert len(executions) == 1
    assert executions[0].status == AssetGraphExecutionStatus.QUEUED
    assert executions[0].attempts == 0
    assert executions[0].dead_lettered_at is None
