"""Bundled relationships participate in admission, graphs and frozen inputs."""

import hashlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.binary.builders_full import (
    build_network_graph_binary_artifact,
)
from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion
from backend.core.network.projections.gated_counts import gated_projection_counts
from backend.core.network.projections.viewer_analysis import projection_viewer_analysis
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_input_snapshots import (
    OntologyOperationInputSnapshot,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.project_branches import ProjectBranch
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_admission import hidden_ids
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_bundled_relationship_access import Source
from backend.tests.integration.access.test_history_access_concurrency import _wait_for_lock
from backend.tests.integration.access.test_history_data_access_inheritance import _classify, _grant
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.fixture(autouse=True)
def _remove_graph_history(owner_engine, access_fixture):
    yield
    with owner_engine.begin() as connection:
        for table in ("network_graph_projection_edges", "network_graph_projection_nodes"):
            connection.execute(
                text(
                    f"DELETE FROM {table} WHERE projection_id IN "
                    "(SELECT id FROM network_graph_projections WHERE project_id=:p)"
                ),
                {"p": access_fixture.project},
            )
        for table in (
            "network_graph_projections",
            "ontology_operation_runs",
            "ontology_operation_type_definitions",
        ):
            connection.execute(
                text(f"DELETE FROM {table} WHERE project_id=:p"), {"p": access_fixture.project}
            )


def _graph(session, f):
    nodes = [
        Entity(project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name=n)
        for n in ("Source", "Target")
    ]
    session.add_all(nodes)
    session.flush()
    edge = uuid.uuid4()
    Source(session, f).bundle(session, nodes[0].id, [(edge, nodes[1].id)])
    projection = NetworkGraphProjection(
        project_id=f.project,
        tenant_id=f.tenant,
        graph_signature="bundled-reader",
        layout_algorithm="forceatlas2",
        node_count=2,
        edge_count=1,
        community_count=1,
    )
    session.add(projection)
    session.flush()
    for index, node in enumerate(nodes):
        session.add(
            NetworkGraphProjectionNode(
                projection_id=projection.id,
                tenant_id=f.tenant,
                entity_id=node.id,
                x=float(index),
                y=0.0,
                lod_rank=index,
                degree=1,
                community=0,
            )
        )
    session.add(
        NetworkGraphProjectionEdge(
            projection_id=projection.id,
            tenant_id=f.tenant,
            relationship_id=edge,
            from_entity_id=nodes[0].id,
            to_entity_id=nodes[1].id,
            relationship_type="signed_by",
            lod_rank=0,
        )
    )
    intern_requirements(
        session,
        f.project,
        AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
    )
    session.commit()
    return projection, nodes, edge


def test_bundle_ids_are_admitted_and_counted_in_packed_and_viewer_graphs(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        projection, nodes, edge = _graph(session, f)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert hidden_ids(session, f.project, AssetKind.RELATIONSHIP, [edge]) == set()
        assert hidden_ids(session, uuid.uuid4(), AssetKind.RELATIONSHIP, [edge]) == {edge}
        counts = gated_projection_counts(session, projection)
        assert (counts.entities, counts.relationships, counts.communities) == (2, 1, 1)
        analysis = projection_viewer_analysis(session, projection)
        assert [analysis.metrics[str(node.id)]["degree"] for node in nodes] == [1, 1]
        exclusion = projection_artifact_exclusion(session, projection=projection)
        assert exclusion.edge_count == 0
        for labels in (False, True):
            _, artifact = build_network_graph_binary_artifact(
                session, projection=projection, include_labels=labels
            )
            assert artifact["edge_count"] == 1


def test_hidden_bundled_inputs_make_operation_graph_incomplete(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        _, nodes, edge = _graph(session, f)
    _classify(owner_engine, f, nodes[1].id, restricted=True)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert hidden_ids(session, f.project, AssetKind.RELATIONSHIP, [edge]) == {edge}
        params = {"p": f.project, "frontier": [nodes[0].id], "visible": []}
        sql = text(
            "SELECT lodge_graph_input_complete(:p,:frontier,:visible,'outgoing',"
            "NULL,ARRAY['accepted']::text[],NULL)"
        )
        assert session.scalar(sql, params) is False
        params["visible"] = [edge]
        assert session.scalar(sql, params) is True
        assert (
            session.scalar(
                text(
                    "SELECT lodge_graph_input_complete(:p,:frontier,:visible,"
                    "'incoming',NULL,ARRAY['accepted']::text[],NULL)"
                ),
                params,
            )
            is True
        )


@pytest.mark.parametrize("capture_order", ["before", "after", "concurrent"])
def test_saved_bundled_graph_inputs_retain_later_requirements(
    engine, owner_engine, access_fixture, capture_order
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        _, nodes, edge = _graph(session, f)
        operation = OntologyOperationTypeDefinition(
            project_id=f.project,
            tenant_id=f.tenant,
            name="bundle_" + uuid.uuid4().hex,
            display_name="Bundled inputs",
            target_entity_type="record",
        )
        session.add(operation)
        session.flush()
        run = OntologyOperationRun(
            project_id=f.project,
            tenant_id=f.tenant,
            operation_type_id=operation.id,
            target_entity_id=nodes[0].id,
        )
        session.add(run)
        session.commit()
        run_id = run.id
    if capture_order == "after":
        _classify(owner_engine, f, nodes[1].id, restricted=True)
    encoded = json.dumps({"entities": [], "relationships": [{"id": str(edge)}]})
    with Session(owner_engine, expire_on_commit=False) as session:
        snapshot = OntologyOperationInputSnapshot(
            project_id=f.project,
            tenant_id=f.tenant,
            operation_run_id=run_id,
            snapshot=encoded,
            sha256=hashlib.sha256(encoded.encode()).hexdigest(),
        )
        session.add(snapshot)
        if capture_order == "concurrent":
            session.flush()
            requirement = intern_requirements(
                session,
                f.project,
                AccessRequirements(
                    frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})
                ),
            )
            pids, started = [], Event()

            def classify_while_capturing():
                with Session(owner_engine) as writer:
                    writer.execute(text("SET LOCAL lock_timeout='8s'"))
                    pids.append(writer.scalar(text("SELECT pg_backend_pid()")))
                    started.set()
                    writer.execute(
                        text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
                        {"tuple": requirement, "id": nodes[1].id},
                    )
                    writer.commit()

            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(classify_while_capturing)
                try:
                    assert started.wait(10)
                    _wait_for_lock(owner_engine, pids[0])
                finally:
                    session.commit()
                future.result(timeout=15)
        else:
            session.commit()
        snapshot_id = snapshot.id
    if capture_order == "before":
        _classify(owner_engine, f, nodes[1].id, restricted=True)

    def read():
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            return session.scalar(
                text("SELECT snapshot FROM ontology_operation_input_snapshots WHERE id=:id"),
                {"id": snapshot_id},
            )

    assert read() is None
    grant = uuid.uuid4()
    _grant(owner_engine, f, grant, allowed=True)
    assert read() == encoded
    _classify(owner_engine, f, nodes[1].id, restricted=False)
    _grant(owner_engine, f, grant, allowed=False)
    assert read() is None


def test_benchmark_bundle_sources_validate_exact_revision_and_refuse_busy_sources(
    owner_engine, access_fixture, monkeypatch
):
    import os
    from types import SimpleNamespace

    from backend.modules.permissions.data_access.aggregate_privacy import DisclosureRefused
    from backend.modules.permissions.data_access.aggregate_sources import (
        _manifest,
        validate_source_revisions,
    )
    from backend.tests.integration.access.test_access_aggregate_worker import system_scope
    from backend.workers import access_context

    f = access_fixture
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    with Session(owner_engine, expire_on_commit=False) as session:
        _, _, edge = _graph(session, f)
    source = SimpleNamespace(
        kind=AssetKind.RELATIONSHIP, id=edge, properties=("relationship_type",)
    )
    definition = SimpleNamespace(sources=[source])
    with system_scope(), Session(owner_engine) as session:
        manifest = _manifest(session, f.project, source, lock=False)
        assert manifest["record"]["id"] == str(edge)
        assert manifest["record"]["relationship_type"] == "signed_by"
        assert len(manifest["bundle_observations"]) == 1
        validate_source_revisions(session, f.project, definition, (manifest,))
        session.commit()
    with owner_engine.connect() as writer:
        writer.execute(
            text(
                "SELECT 1 FROM tabular_relationship_bundles "
                "WHERE relationship_ids @> ARRAY[CAST(:id AS uuid)] FOR UPDATE"
            ),
            {"id": edge},
        )
        with system_scope(), Session(owner_engine) as session:
            with pytest.raises(DisclosureRefused, match="busy"):
                validate_source_revisions(session, f.project, definition, (manifest,))
        writer.rollback()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE tabular_relationship_bundles SET "
                "valid_from_values=ARRAY['2026-01-01'::timestamptz] "
                "WHERE relationship_ids @> ARRAY[CAST(:id AS uuid)]"
            ),
            {"id": edge},
        )
    with system_scope(), Session(owner_engine) as session:
        with pytest.raises(DisclosureRefused, match="changed"):
            validate_source_revisions(session, f.project, definition, (manifest,))


def test_repeated_bundle_observations_count_one_logical_edge_in_live_graph(
    engine, owner_engine, access_fixture
):
    from backend.core.network.graph.builder import build_project_graph

    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        _, nodes, edge = _graph(session, f)
        Source(session, f).bundle(session, nodes[0].id, [(edge, nodes[1].id)])
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        graph, _ = build_project_graph(session, f.project)
        assert graph.number_of_edges() == 1
        assert graph.graph["relationship_pair_count"] == 1
        relationship = graph[str(nodes[0].id)][str(nodes[1].id)]
        assert relationship["parallel_relationship_count"] == 1
        assert relationship["evidence_count"] == 2


def test_benchmark_validation_accepts_main_bundled_relationship_source(
    owner_engine, access_fixture
):
    from types import SimpleNamespace

    from backend.modules.permissions.data_access.aggregate_store import _validate, disclosure_policy

    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        _, _, edge = _graph(session, f)
        definition = SimpleNamespace(
            sources=[SimpleNamespace(kind=AssetKind.RELATIONSHIP, id=edge)],
            privacy=SimpleNamespace(disclosurepolicy=disclosure_policy(session, f.project)),
            resultaudience=SimpleNamespace(scopes=(), markings=()),
        )
        _validate(session, f.project, definition)


def test_actual_benchmark_worker_releases_bundled_sources_and_revokes_changed_evidence(
    owner_engine, engine, access_fixture, monkeypatch
):
    import os

    from backend.modules.permissions.data_access.aggregate_publication import read_result
    from backend.modules.permissions.data_access.aggregate_rules import AggregateReleaseDefinition
    from backend.modules.permissions.data_access.aggregate_store import (
        disclosure_policy,
        save_benchmark,
    )
    from backend.modules.permissions.data_access.authority import Actor
    from backend.tests.integration.access.test_access_aggregate_worker import run_job
    from backend.workers import access_aggregates as worker
    from backend.workers import access_context

    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine, expire_on_commit=False) as session:
        session.execute(text("UPDATE users SET is_admin=true WHERE id=:id"), {"id": actor})
        nodes = [
            Entity(project_id=f.project, tenant_id=f.tenant, entity_type="record", canonical_name=n)
            for n in ("Source", "A", "B", "C")
        ]
        session.add_all(nodes)
        session.flush()
        edges = [uuid.uuid4() for _ in nodes[1:]]
        Source(session, f).bundle(
            session, nodes[0].id, list(zip(edges, (n.id for n in nodes[1:]), strict=True))
        )
        definition = AggregateReleaseDefinition.model_validate(
            {
                "sources": [
                    {"kind": "relationship", "id": str(edge), "properties": ["to_entity_id"]}
                    for edge in edges
                ],
                "metric": {"operation": "count"},
                "protectedunit": {"property": "to_entity_id"},
                "cohort": {"unit_ids": [str(node.id) for node in nodes[1:]]},
                "resultaudience": {},
                "privacy": {
                    "min_distinct_units": 2,
                    "max_dominance": 1,
                    "min_changed_units": 2,
                    "disclosurepolicy": str(disclosure_policy(session, f.project)),
                },
            }
        )
        rule = save_benchmark(
            session,
            f.project,
            Actor(actor, administrator=True),
            name="Bundled count",
            definition=definition,
        )["id"]
        session.commit()
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(worker, "get_session", lambda: Session(owner_engine))
    monkeypatch.setattr(worker, "progress_session", lambda: Session(owner_engine))
    benchmark = f, actor, rule, edges
    try:
        run_job(owner_engine, benchmark, "approve")
        release = run_job(owner_engine, benchmark, "release")
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            result = read_result(session, f.project, rule)
            assert result["id"] == release
            assert result["result"]["cells"] == [{"group": [], "value": 3}]
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE tabular_relationship_bundles SET "
                    "valid_from_values=array_fill('2026-01-01'::timestamptz,ARRAY[3]) "
                    "WHERE project_id=:p"
                ),
                {"p": f.project},
            )
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert read_result(session, f.project, rule) is None
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM projects WHERE id=:p"), {"p": f.project})


def test_bundle_id_admission_and_history_sources_obey_the_selected_branch(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        _, nodes, _ = _graph(session, f)
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Draft")
        session.add(branch)
        session.flush()
        edge = uuid.uuid4()
        Source(session, f).bundle(session, nodes[0].id, [(edge, nodes[1].id)], branch=branch.id)
        session.commit()
        source = text("SELECT id FROM lodge_private.history_relationship_sources(:p,:ids,:branch)")
        assert session.scalars(source, {"p": f.project, "ids": [edge], "branch": None}).all() == []
        assert session.scalars(
            source, {"p": f.project, "ids": [edge], "branch": branch.id}
        ).all() == [edge]
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert hidden_ids(session, f.project, AssetKind.RELATIONSHIP, [edge]) == {edge}
        with selected_branch_scope(branch.id):
            assert hidden_ids(session, f.project, AssetKind.RELATIONSHIP, [edge]) == set()


def test_packed_analytics_cancel_during_native_centrality_and_close_read_cursors(
    engine, owner_engine, access_fixture
):
    from backend.core.network.projections.binary.build_control import (
        BinaryArtifactCancelled,
        BinaryBuildControl,
        binary_build_control,
    )
    from backend.core.network.projections.binary.open_analysis import open_projection_analysis

    f = access_fixture
    with Session(owner_engine, expire_on_commit=False) as session:
        projection, nodes, _ = _graph(session, f)
    # A restricted node the reader may see: the graph is caller-dependent, so the
    # reader's own analysis runs (an open graph shares the stored one instead).
    _classify(owner_engine, f, nodes[1].id, restricted=True)
    _grant(owner_engine, f, uuid.uuid4(), allowed=True)
    stages = []
    control = BinaryBuildControl(
        progress=lambda phase, *_: stages.append(phase),
        cancel=lambda: False,
        cancel_fresh=lambda: stages[-1] == "graph_betweenness",
    )
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with binary_build_control(control), pytest.raises(BinaryArtifactCancelled):
            open_projection_analysis(session, projection)
        assert session.scalar(text("SELECT 1")) == 1
        assert not session.info["_network_open_analytics"]
