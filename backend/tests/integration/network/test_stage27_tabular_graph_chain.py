"""Durable tabular materialization -> property index -> graph chain."""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlmodel import Session, col, func, select

import backend.core.network.projections.materialization as graph_materialization_module
import backend.core.runtime.sessions as runtime_sessions
import backend.modules.asset_graph.assets  # noqa: F401 - concrete registrations
import backend.modules.asset_graph.assets.network_graph_projection as graph_asset_module
import backend.modules.asset_graph.sensors.concrete  # noqa: F401 - concrete registrations
import backend.modules.asset_graph.sensors.concrete.network_graph_projection as graph_sensor_module
import backend.modules.asset_graph.sensors.concrete.tabular_ontology as tabular_sensor_module
import backend.workers.runtime as worker_runtime
import backend.workers.tabular_property_index as property_index_worker
from backend.core.runtime import Claimed, claim_run
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.events.domain_events import DomainEvent
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph import add_partition_key, dispatch_sensor_triggered_assets
from backend.modules.asset_graph.assets.tabular_ontology import TABULAR_ONTOLOGY_PARTITION_SPEC
from backend.modules.asset_graph.dispatch.single import dispatch_single_asset
from backend.modules.ontology.projection.async_runs import claim_materialization_run
from backend.modules.ontology.tabular_mapping.property_index_runs import PROPERTY_INDEX_RUN_KIND
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _entities,
    _mapping,
    _patch_rows,
    _seed_ontology,
)
from backend.tests.support.branch_worker import branch_worker_scope
from backend.workers.tabular_materialization import execute_materialization_run

pytestmark = pytest.mark.integration


class _Lease:
    def check(self) -> None:
        return None

    def prepare_terminalization(self) -> None:
        return None


def _ensure_chain_sensors() -> None:
    """Restore concrete sensors if a preceding unit test cleared registries."""

    from backend.modules.asset_graph.sensors import all_sensors

    names = {definition.name for definition in all_sensors()}
    if "tabular-ontology-on-datatable-materialized" not in names:
        importlib.reload(tabular_sensor_module)
    if "network-graph-projection-on-ontology-graph-change" not in names:
        importlib.reload(graph_sensor_module)


@pytest.fixture
def system_worker(db_session: Session) -> Iterator[None]:
    """The whole chain runs in the workers' system scope, as sensors dispatch it."""
    with branch_worker_scope(db_session):
        yield


@pytest.mark.usefixtures("system_worker")
def test_tabular_child_and_graph_retry_are_durable_and_convergent(
    db_session: Session,
    session_factory,
    project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A graph failure after child success cannot report a complete chain."""

    # Progress publishes through a separate connection in production. Sharing
    # this test's savepoint Session would commit the binary export's savepoint.
    from backend.models.tenants.tenants import Tenant
    from backend.modules.asset_graph.dispatch.progress import GraphProgress

    if db_session.get(Tenant, project.tenant_id) is None:
        db_session.add(Tenant(id=project.tenant_id, name="Graph chain tenant", slug="graph-chain"))
        db_session.flush()
    original_progress_init = GraphProgress.__init__
    progress_engine = db_session.get_bind().engine
    monkeypatch.setattr(
        "backend.core.db.session._session_factory",
        lambda: Session(db_session.get_bind(), join_transaction_mode="create_savepoint"),
    )

    def separate_progress(self, *args, **kwargs):
        kwargs["session_factory"] = lambda: Session(progress_engine)
        original_progress_init(self, *args, **kwargs)

    monkeypatch.setattr(GraphProgress, "__init__", separate_progress)
    _ensure_chain_sensors()
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["account"],
    )
    table = _datatable(
        db_session,
        project,
        name="Accounts",
        columns=_columns("account_id", "name"),
        pk_columns=["account_id"],
        row_count=1,
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type="account",
        identity_columns=["account_id"],
        name_column="name",
    )
    _patch_rows(monkeypatch, {table.id: [{"account_id": "a-1", "name": "Acme"}]})

    add_partition_key(db_session, TABULAR_ONTOLOGY_PARTITION_SPEC, str(mapping.id))
    asset_result = dispatch_single_asset(
        db_session,
        "tabular_ontology",
        partition_key=str(mapping.id),
        include_upstream=False,
    )
    assert asset_result.failed == 0
    queued_parent = db_session.exec(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id
        )
    ).one()

    # Claim and execute the queued run through the real worker path. This
    # exercises phase_checkpoint's transactional child scheduling and the
    # post-terminal broker offer instead of manufacturing the child in a test.
    parent_claim = claim_materialization_run(db_session, run_id=queued_parent.id)
    assert isinstance(parent_claim, Claimed)
    db_session.commit()
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(runtime_sessions, "progress_session", session_factory)
    monkeypatch.setattr(property_index_worker, "progress_session", session_factory)
    dispatched_children: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(
        property_index_worker.run_tabular_property_index_actor,
        "send",
        lambda run_id, **kwargs: dispatched_children.append((run_id, kwargs)),
    )
    execute_materialization_run(
        run_id=queued_parent.id,
        lease=_Lease(),  # type: ignore[arg-type]
        lease_token=parent_claim.lease_token,
        include_inferred_relationships=False,
    )
    db_session.expire_all()
    completed = db_session.get(TabularOntologyMaterializationRun, queued_parent.id)
    assert completed is not None
    assert completed.status == "completed"
    child = db_session.exec(
        select(TabularOntologyPropertyIndexRun).where(
            col(TabularOntologyPropertyIndexRun.materialization_run_id) == completed.id
        )
    ).one()
    assert dispatched_children == [(str(child.id), {"project_branch_id": None})]

    child_claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(child_claim, Claimed)
    db_session.commit()
    property_index_worker.execute_property_index_run(
        run_id=child.id,
        lease=_Lease(),  # type: ignore[arg-type]
        lease_token=child_claim.lease_token,
    )
    db_session.expire_all()
    indexed = db_session.get(TabularOntologyPropertyIndexRun, child.id)
    assert indexed is not None
    assert indexed.status == "completed"

    real_graph_materializer = (
        graph_materialization_module.materialize_committed_network_graph_projection
    )

    def fail_graph(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("graph projection unavailable")

    monkeypatch.setattr(
        graph_asset_module,
        "materialize_committed_network_graph_projection",
        fail_graph,
    )
    # The finished property index queued one graph refresh, held back briefly so
    # that several mappings finishing together share it.
    queued_graph = db_session.exec(
        select(AssetGraphExecution).where(
            col(AssetGraphExecution.asset_key) == "network_graph_projection",
            col(AssetGraphExecution.partition_key) == str(project.id),
        )
    ).one()
    assert queued_graph.status == AssetGraphExecutionStatus.QUEUED
    assert queued_graph.next_attempt_at is not None
    first_tick = dispatch_sensor_triggered_assets(
        db_session,
        lookback=timedelta(hours=1),
        now=queued_graph.next_attempt_at,
    )
    assert first_tick.run is not None

    graph_execution = db_session.exec(
        select(AssetGraphExecution).where(
            col(AssetGraphExecution.asset_key) == "network_graph_projection",
            col(AssetGraphExecution.partition_key) == str(project.id),
        )
    ).one()
    assert graph_execution.status == AssetGraphExecutionStatus.QUEUED
    assert graph_execution.last_error == "graph projection unavailable"
    db_session.expire_all()
    graph_execution = db_session.get(AssetGraphExecution, graph_execution.id)
    persisted_parent = db_session.get(TabularOntologyMaterializationRun, completed.id)
    persisted_child = db_session.get(TabularOntologyPropertyIndexRun, child.id)
    assert graph_execution is not None
    assert graph_execution.status == AssetGraphExecutionStatus.QUEUED
    assert graph_execution.last_error == "graph projection unavailable"
    assert persisted_parent is not None and persisted_parent.status == "completed"
    assert persisted_child is not None and persisted_child.status == "completed"
    assert graph_execution.status != AssetGraphExecutionStatus.SUCCEEDED

    monkeypatch.setattr(
        graph_asset_module,
        "materialize_committed_network_graph_projection",
        real_graph_materializer,
    )
    graph_execution.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.add(graph_execution)
    db_session.commit()
    retry_tick = dispatch_sensor_triggered_assets(
        db_session,
        lookback=timedelta(hours=1),
        now=datetime.now(timezone.utc),
    )
    assert retry_tick.run is not None
    db_session.expire_all()
    graph_execution = db_session.get(AssetGraphExecution, graph_execution.id)
    assert graph_execution is not None
    assert graph_execution.status == AssetGraphExecutionStatus.SUCCEEDED
    assert db_session.exec(select(func.count(NetworkGraphProjection.id))).one() == 1
    assert (
        db_session.exec(
            select(func.count(AssetGraphExecution.id)).where(
                col(AssetGraphExecution.asset_key) == "network_graph_projection",
                col(AssetGraphExecution.partition_key) == str(project.id),
            )
        ).one()
        == 1
    )
    assert (
        db_session.exec(
            select(func.count(DomainEvent.id)).where(
                col(DomainEvent.project_id) == project.id,
                col(DomainEvent.verb) == "ontology.tabular.materialized",
            )
        ).one()
        == 1
    )

    projection = db_session.exec(
        select(NetworkGraphProjection).where(col(NetworkGraphProjection.project_id) == project.id)
    ).one()
    projection_id = projection.id
    assert projection.node_count == 1

    unchanged = real_graph_materializer(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    assert unchanged.id == projection_id
    assert unchanged.graph_signature == projection.graph_signature
    assert unchanged.node_count == projection.node_count

    entity = _entities(db_session, project)[0]
    entity.mention_count = 1
    entity.updated_at = datetime.now(timezone.utc) + timedelta(seconds=1)
    db_session.add(entity)
    db_session.commit()
    affected = real_graph_materializer(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    assert affected.id == projection_id
    assert affected.metadata_json["layout_incremental"] == 1
