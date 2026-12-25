"""Focused contracts for graph closeout durability and completeness."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections import geo_prewarm
from backend.core.network.projections import materialization as projection_materialization
from backend.core.network.projections.materialization import materialize_network_graph_projection
from backend.models.projects.projects import Project
from backend.tests.unit.network.test_network_graph_projection_materialization import _seed_graph

pytestmark = pytest.mark.unit


def test_closeout_always_builds_full_artifact_above_100k_nodes(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_graph(db_session, project)
    original_materialize = projection_materialization.materialize_network_graph_projection
    artifact_calls: list[dict[str, object]] = []

    def materialize_large(*args, **kwargs):
        projection = original_materialize(*args, **kwargs)
        projection.node_count = 100_001
        return projection

    monkeypatch.setattr(
        projection_materialization,
        "materialize_network_graph_projection",
        materialize_large,
    )
    monkeypatch.setattr(
        projection_materialization,
        "ensure_network_graph_binary_artifact",
        lambda *_args, **kwargs: artifact_calls.append(kwargs) or (b"", {}),
    )
    monkeypatch.setattr(
        geo_prewarm,
        "prewarm_network_graph_geo_world_artifact",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        projection_materialization,
        "maintain_committed_network_graph_projection_tables",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(
        projection_materialization,
        "_assert_committed_projection_present",
        lambda *_args, **_kwargs: None,
    )

    projection_materialization.materialize_committed_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )

    assert len(artifact_calls) == 1
    assert artifact_calls[0]["return_data"] is False


def test_committed_projection_assertion_rejects_partial_row_sets(
    db_session: Session,
    project: Project,
) -> None:
    _seed_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()

    with pytest.raises(RuntimeError, match="node row count mismatch"):
        projection_materialization._assert_committed_projection_present(
            db_session,
            projection_id=projection.id,
            expected_node_count=projection.node_count + 1,
            expected_edge_count=projection.edge_count,
            phase="partial test",
        )


@pytest.mark.parametrize("artifact_fails", [False, True])
def test_closeout_commits_projection_before_artifact_build(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    artifact_fails: bool,
) -> None:
    _seed_graph(db_session, project)
    observed: list[bool] = []

    def build_artifact(*args, **kwargs):
        projection = kwargs["projection"]
        # A separate connection cannot see the writer's uncommitted rows.
        with Session(db_session.get_bind()) as observer:
            projection_materialization._assert_committed_projection_present(
                observer,
                projection_id=projection.id,
                expected_node_count=projection.node_count,
                expected_edge_count=projection.edge_count,
                phase="independent artifact reader",
            )
        observed.append(True)
        if artifact_fails:
            raise RuntimeError("injected artifact storage failure")
        return b"", {}

    monkeypatch.setattr(
        projection_materialization,
        "ensure_network_graph_binary_artifact",
        build_artifact,
    )
    monkeypatch.setattr(
        geo_prewarm,
        "prewarm_network_graph_geo_world_artifact",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        projection_materialization,
        "maintain_committed_network_graph_projection_tables",
        lambda *_args, **_kwargs: False,
    )

    def closeout() -> None:
        projection_materialization.materialize_committed_network_graph_projection(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )

    if artifact_fails:
        with pytest.raises(RuntimeError, match="injected artifact storage failure"):
            closeout()
        db_session.rollback()
        with Session(db_session.get_bind()) as observer:
            assert (
                observer.execute(
                    text("SELECT count(*) FROM network_graph_projections WHERE project_id = :id"),
                    {"id": project.id},
                ).scalar_one()
                == 1
            )
    else:
        closeout()

    assert observed == [True]


def test_the_geo_prewarm_commits_after_each_artifact_and_leaves_placement_alone(
    monkeypatch,
) -> None:
    """Publishing an artifact locks the projection row; without a commit per
    artifact that lock spanned every following build (minutes on a large graph, with
    API readers queued behind it). Placement was applied moments earlier."""
    from types import SimpleNamespace

    import backend.core.network.projections.geo_prewarm as materialization

    events: list[str] = []

    def _build(_session, **kwargs):
        events.append(f"build:{kwargs.get('color_property')}:{kwargs['refresh_placement']}")
        return b"", {}

    monkeypatch.setattr(materialization, "ensure_network_graph_binary_window_artifact", _build)
    monkeypatch.setattr(
        materialization,
        "_recently_requested_views",
        lambda _session, projection: [materialization.WorldView(color_property="region")],
    )
    monkeypatch.setattr(materialization, "window_budget_for_projection", lambda _p, **_k: (10, 10))

    materialization.prewarm_network_graph_geo_world_artifact(
        object(),
        projection=SimpleNamespace(geo_node_count=5),
        commit=lambda: events.append("commit"),
    )

    assert events == ["build:None:False", "commit", "build:region:False", "commit"]
