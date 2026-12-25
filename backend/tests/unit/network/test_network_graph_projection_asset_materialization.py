"""Network graph projection asset materialization tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest

import backend.core.network.projections.materialization as projection_materialization
import backend.modules.asset_graph.assets.network_graph_projection as projection_asset
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.asset_graph.dispatch.status import STALE_RUNNING_TIMEOUT
from backend.tests.unit.network.network_graph_projection_helpers import *  # noqa: F403


def test_projection_asset_runs_post_commit_table_maintenance(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    from backend.core.network.projections.binary import cache
    from backend.modules.object_storage.local import LocalFilesystemBackend

    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr(cache, "get_object_storage", lambda: storage)
    _seed_graph(db_session, project)
    monkeypatch.setattr(
        projection_materialization,
        "maintain_committed_network_graph_projection_tables",
        lambda _session, **_kwargs: None,
    )

    result = materialize_network_graph_projection_asset(
        context=_context(db_session, project=project)
    )

    projection = db_session.get(NetworkGraphProjection, uuid.UUID(result["projection_id"]))
    assert projection is not None
    assert projection.node_count == 2
    assert projection.edge_count == 1
    assert projection.metadata_json["post_commit_projection_table_maintenance_sec"] >= 0


def test_projection_asset_installs_tenant_scope_for_object_storage(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: list[uuid.UUID | None] = []

    def _materialize(*_args, **_kwargs):
        observed.append(get_tenant_id())
        return SimpleNamespace(
            id=uuid.uuid4(),
            node_count=0,
            edge_count=0,
            graph_signature="empty",
            layout_algorithm="none",
        )

    monkeypatch.setattr(
        projection_asset,
        "materialize_committed_network_graph_projection",
        _materialize,
    )

    projection_asset.materialize_network_graph_projection_asset(
        context=_context(db_session, project=project)
    )

    assert observed == [project.tenant_id]


class _StopAtDeadline(Exception):
    pass


def test_projection_asset_runs_under_its_own_budget(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The default rebuild budget renews only when graph work advances."""
    budgets: list[float] = []

    def from_now(cls: object, seconds: float = 300.0, *, renew_on_progress: bool = False) -> None:
        assert renew_on_progress
        budgets.append(seconds)
        raise _StopAtDeadline()

    monkeypatch.setattr(projection_asset.GraphExecutionDeadline, "from_now", classmethod(from_now))
    with pytest.raises(_StopAtDeadline):
        projection_asset.materialize_network_graph_projection_asset(
            context=_context(db_session, project=project)
        )
    budget = projection_asset.NETWORK_GRAPH_PROJECTION_RUN_BUDGET
    assert budgets == [budget.total_seconds()]
    assert timedelta(minutes=5) < budget < STALE_RUNNING_TIMEOUT
