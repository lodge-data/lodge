"""Packed graph artifacts hold only open records, the same bytes for every caller.

The packed binary artifacts are cached per projection and served to every
caller with ``ontology.data.read``; there is no per-caller filtering point. A
restricted entity or relationship is therefore absent for every caller, entitled
ones included, and the artifact carries an identity of the open population so
that restricting a previously open record invalidates it (``graph_signature``
and ``node_count`` cannot see that change).
"""

from __future__ import annotations

import json
import struct
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import pytest
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.binary.cache import (
    ensure_network_graph_binary_artifact,
    ensure_network_graph_binary_ids_artifact,
    ensure_network_graph_binary_window_artifact,
    get_network_graph_binary_artifact_metadata,
)
from backend.core.network.projections.binary.exclusion import (
    ARTIFACT_EXCLUSION_TOKEN_KEY,
    NO_EXCLUSION,
    projection_artifact_exclusion,
)
from backend.core.network.projections.binary.matching import _artifact_matches_projection
from backend.core.network.projections.binary.queries import _geo_related_entity_ids_sql
from backend.core.network.projections.binary.read_authority import prepare_binary_read
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_SECRET_NAME = "Kestrel Restricted Facility"
_OPEN_NAME = "Kestrel Open Person"


@dataclass
class Graph:
    projection: NetworkGraphProjection
    open_id: uuid.UUID
    secret_id: uuid.UUID
    defined: AthleteKeys
    reader: AccessPrincipal


def _packed_header(payload: bytes) -> dict:
    header_size = struct.unpack_from("<I", payload, 8)[0]
    return json.loads(payload[12 : 12 + header_size])


def _entity(session: Session, project: Project, name: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        properties={},
    )
    session.add(entity)
    session.flush()
    return entity


def _add_node(
    session: Session, projection: NetworkGraphProjection, entity_id: uuid.UUID, index: int
) -> None:
    session.add(
        NetworkGraphProjectionNode(
            projection_id=projection.id,
            tenant_id=projection.tenant_id,
            entity_id=entity_id,
            x=float(index),
            y=0.0,
            degree=0,
            community=0,
            pagerank=0.1,
            betweenness=0.0,
            lod_rank=index,
        )
    )
    session.flush()


def _add_edge(
    session: Session,
    projection: NetworkGraphProjection,
    source: uuid.UUID,
    target: uuid.UUID,
    rank: int,
) -> EntityRelationship:
    relationship = EntityRelationship(
        tenant_id=projection.tenant_id,
        project_id=projection.project_id,
        from_entity_id=source,
        to_entity_id=target,
        relationship_type="knows",
        properties={},
    )
    with owner_role(session):
        session.add(relationship)
        session.flush()
        session.add(
            NetworkGraphProjectionEdge(
                tenant_id=projection.tenant_id,
                projection_id=projection.id,
                relationship_id=relationship.id,
                from_entity_id=source,
                to_entity_id=target,
                relationship_type="knows",
                lod_rank=rank,
            )
        )
        session.flush()
    session.expunge(relationship)
    return relationship


@contextmanager
def _as(graph: Graph, project: Project) -> Iterator[None]:
    with tenant_scope(project.tenant_id), principal_scope(graph.reader):
        yield


@pytest.fixture
def graph(db_session: Session, project: Project, member: User) -> Graph:
    """Two nodes, one restricted to holders of ``team=staff``."""
    open_entity = _entity(db_session, project, _OPEN_NAME)
    secret_entity = _entity(db_session, project, _SECRET_NAME)
    row = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        node_count=2,
        edge_count=0,
        community_count=1,
        graph_signature="exclusion-signature",
        layout_algorithm="forceatlas2",
    )
    db_session.add(row)
    db_session.flush()
    for index, entity in enumerate((open_entity, secret_entity)):
        _add_node(db_session, row, entity.id, index)
    open_id, secret_id = open_entity.id, secret_entity.id
    defined = define_dimension(db_session, project, "team", ["staff", "other"])
    restrict_entity(db_session, defined, secret_id, "staff")
    db_session.commit()
    return Graph(row, open_id, secret_id, defined, AccessPrincipal("user", str(member.id)))


@pytest.mark.parametrize("entitled", [False, True])
def test_full_artifacts_leave_out_a_restricted_entity_for_every_caller(
    db_session: Session, project: Project, graph: Graph, entitled: bool
) -> None:
    if entitled:
        grant_principal(db_session, graph.defined, graph.reader, "staff")
    with _as(graph, project):
        for include_labels in (True, False):
            payload, artifact = ensure_network_graph_binary_artifact(
                db_session, projection=graph.projection, include_labels=include_labels
            )
            assert _SECRET_NAME.encode() not in payload
            assert graph.secret_id.bytes not in payload
            assert artifact["node_count"] == 1
            assert artifact[ARTIFACT_EXCLUSION_TOKEN_KEY].startswith("open:")
            if include_labels:
                assert _OPEN_NAME.encode() in payload


def test_entitled_and_unentitled_callers_have_distinct_artifact_identities(
    db_session: Session, project: Project, graph: Graph, admin_user: User
) -> None:
    grant_principal(db_session, graph.defined, AccessPrincipal("user", str(admin_user.id)), "staff")
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        entitled = projection_artifact_exclusion(db_session, projection=graph.projection)
        ensure_network_graph_binary_artifact(
            db_session, projection=graph.projection, include_labels=True
        )
    db_session.info.pop("_binary_artifact_exclusions", None)
    with _as(graph, project):
        unentitled = projection_artifact_exclusion(db_session, projection=graph.projection)
        assert unentitled.token != entitled.token
        assert unentitled.count == entitled.count
        assert (
            get_network_graph_binary_artifact_metadata(
                graph.projection, exclusion=unentitled, include_labels=True
            )
            is None
        )


def test_ids_and_window_artifacts_leave_out_a_restricted_entity(
    db_session: Session, project: Project, graph: Graph
) -> None:
    with _as(graph, project):
        ids_payload, ids_artifact = ensure_network_graph_binary_ids_artifact(
            db_session, projection=graph.projection
        )
        window_payload, window_artifact = ensure_network_graph_binary_window_artifact(
            db_session,
            projection=graph.projection,
            max_nodes=10,
            max_edges=10,
            include_labels=True,
        )
    assert _SECRET_NAME.encode() not in ids_payload
    assert graph.secret_id.bytes not in ids_payload
    assert ids_artifact["node_count"] == 1
    assert _SECRET_NAME.encode() not in window_payload
    assert window_artifact["node_count"] == 1
    # Published totals count open records too: a raw stored total beside the
    # open-only packed count would say how many entities are restricted.
    assert _packed_header(ids_payload)["total_node_count"] == 1
    window_header = _packed_header(window_payload)
    assert window_header["total_node_count"] == 1
    assert window_header["graph_window"]["has_more_nodes"] is False


def test_restricting_an_open_entity_invalidates_a_prebuilt_artifact(
    db_session: Session, project: Project, graph: Graph
) -> None:
    with _as(graph, project):
        ensure_network_graph_binary_artifact(
            db_session, projection=graph.projection, include_labels=True
        )
        before = projection_artifact_exclusion(db_session, projection=graph.projection)
        assert (
            get_network_graph_binary_artifact_metadata(
                graph.projection, exclusion=before, include_labels=True
            )
            is not None
        )
    # The unentitled caller will no longer see the newly restricted entity, so
    # only an identity of the OPEN population can notice the change for them.
    restrict_entity(db_session, graph.defined, graph.open_id, "other")
    db_session.commit()
    db_session.info.pop("_binary_artifact_exclusions", None)
    with _as(graph, project):
        after = projection_artifact_exclusion(db_session, projection=graph.projection)
        assert after.token != before.token
        assert after.count == 2
        assert (
            get_network_graph_binary_artifact_metadata(
                graph.projection, exclusion=after, include_labels=True
            )
            is None
        ), "an artifact packed before the restriction must not match"


def test_unrestricted_project_keeps_warm_artifacts_valid(
    db_session: Session, project: Project
) -> None:
    entity = _entity(db_session, project, "Plain Person")
    row = NetworkGraphProjection(
        tenant_id=project.tenant_id,
        project_id=project.id,
        node_count=1,
        edge_count=0,
        community_count=1,
        graph_signature="warm-signature",
        layout_algorithm="forceatlas2",
    )
    db_session.add(row)
    db_session.flush()
    _add_node(db_session, row, entity.id, 0)
    db_session.commit()

    exclusion = projection_artifact_exclusion(db_session, projection=row)
    assert exclusion is NO_EXCLUSION
    _, artifact = ensure_network_graph_binary_artifact(
        db_session, projection=row, include_labels=True
    )
    # An artifact written before the token existed carries no token field; the
    # matcher's "" default accepts it while the project has no access tuple.
    legacy = {k: v for k, v in artifact.items() if k != ARTIFACT_EXCLUSION_TOKEN_KEY}
    assert _artifact_matches_projection(legacy, row, exclusion=NO_EXCLUSION, include_labels=True)


def test_exclusion_counts_restricted_entities_and_relationships(
    db_session: Session, project: Project, graph: Graph
) -> None:
    third = _entity(db_session, project, "Third Person")
    _add_node(db_session, graph.projection, third.id, 2)
    _add_edge(db_session, graph.projection, graph.open_id, third.id, 0)
    _add_edge(db_session, graph.projection, graph.secret_id, graph.open_id, 1)
    restricted_link = _add_edge(db_session, graph.projection, third.id, graph.open_id, 2)
    restrict_record(db_session, graph.defined, "entity_relationships", restricted_link.id, "staff")
    graph.projection.node_count = 3
    graph.projection.edge_count = 3
    db_session.add(graph.projection)
    db_session.commit()

    with _as(graph, project):
        exclusion = projection_artifact_exclusion(db_session, projection=graph.projection)
        _, artifact = ensure_network_graph_binary_artifact(
            db_session, projection=graph.projection, include_labels=False
        )
    assert exclusion.count == 1
    # The relationship to the restricted entity and the restricted relationship.
    assert exclusion.edge_count == 2
    assert artifact["node_count"] == 2
    assert artifact["edge_count"] == 1


def test_an_operation_only_restriction_leaves_the_packed_population_unchanged(
    db_session: Session, project: Project, graph: Graph
) -> None:
    with _as(graph, project):
        before = projection_artifact_exclusion(db_session, projection=graph.projection)
    restrict_operation(db_session, graph.defined, "entity", graph.open_id, "export", "other")
    db_session.commit()
    db_session.info.pop("_binary_artifact_exclusions", None)
    with _as(graph, project):
        after = projection_artifact_exclusion(db_session, projection=graph.projection)
        _, artifact = ensure_network_graph_binary_artifact(
            db_session, projection=graph.projection, include_labels=True
        )
    assert after.count == before.count
    assert after.edge_count == before.edge_count
    assert artifact["node_count"] == 1


def test_restricted_records_do_not_conduct_the_hop_frontier(
    db_session: Session, project: Project, graph: Graph
) -> None:
    """A frontier expanding through a restricted record would shift the packed set
    whenever that record's relationships changed."""
    far = _entity(db_session, project, "Reachable Only Through The Restricted One")
    _add_node(db_session, graph.projection, far.id, 2)
    _add_edge(db_session, graph.projection, graph.open_id, graph.secret_id, 0)
    _add_edge(db_session, graph.projection, graph.secret_id, far.id, 1)
    behind_link = _entity(db_session, project, "Behind A Restricted Link")
    _add_node(db_session, graph.projection, behind_link.id, 3)
    restricted_link = _add_edge(db_session, graph.projection, graph.open_id, behind_link.id, 2)
    restrict_record(db_session, graph.defined, "entity_relationships", restricted_link.id, "staff")
    clean = _entity(db_session, project, "Clean Intermediate")
    _add_node(db_session, graph.projection, clean.id, 4)
    _add_edge(db_session, graph.projection, graph.open_id, clean.id, 3)
    clean_id = clean.id
    db_session.commit()

    grant_principal(db_session, graph.defined, graph.reader, "staff")
    with _as(graph, project):
        prepare_binary_read(db_session, graph.projection)
        frontier = {
            row[0]
            for row in db_session.execute(
                _geo_related_entity_ids_sql(),
                {
                    "projection_id": graph.projection.id,
                    "centers": [graph.open_id],
                    "hops": 2,
                },
            ).all()
        }
    # The entitled reader still gets only the open neighbourhood: the
    # traversal feeds a shared artifact.
    assert frontier == {graph.open_id, clean_id}


def test_graph_source_freshness_is_the_same_for_every_viewer(
    db_session: Session, project: Project, graph: Graph, admin_user: User
) -> None:
    from backend.core.middleware.principal_context import principal_scope
    from backend.core.network.projections.signature import network_graph_signature

    grant_principal(db_session, graph.defined, AccessPrincipal("user", str(admin_user.id)), "staff")
    with _as(graph, project):
        uncleared = network_graph_signature(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        cleared = network_graph_signature(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
    assert uncleared == cleared
    from sqlalchemy import text

    with owner_role(db_session):
        db_session.execute(
            text(
                "UPDATE entities SET canonical_name='Changed restricted record', "
                "updated_at=updated_at+interval '1 second' WHERE id=:id"
            ),
            {"id": graph.secret_id},
        )
    with _as(graph, project):
        assert (
            network_graph_signature(db_session, project_id=project.id, tenant_id=project.tenant_id)
            != uncleared
        )


def test_worker_preserves_the_requesting_viewers_artifact_identity(
    db_session: Session, project: Project, graph: Graph
) -> None:
    from types import SimpleNamespace

    from backend.core.network.projections.binary.request_access import (
        request_access_spec,
        request_exclusion,
    )

    grant_principal(db_session, graph.defined, graph.reader, "staff")
    with _as(graph, project):
        inputs = request_access_spec(db_session, graph.projection)
        expected = projection_artifact_exclusion(db_session, projection=graph.projection)
    with owner_role(db_session):
        restored = request_exclusion(
            db_session, SimpleNamespace(filters_json=inputs), graph.projection
        )
    assert restored == expected


@pytest.mark.parametrize("include_labels", [False, True])
def test_packed_metrics_exclude_hidden_topology(
    db_session: Session, project: Project, graph: Graph, include_labels: bool
) -> None:
    from sqlalchemy import text

    db_session.execute(
        text(
            "UPDATE network_graph_projection_nodes SET degree=99, pagerank=0.123 "
            "WHERE projection_id=:id"
        ),
        {"id": graph.projection.id},
    )
    with _as(graph, project):
        payload, _ = ensure_network_graph_binary_artifact(
            db_session, projection=graph.projection, include_labels=include_labels
        )
    header = _packed_header(payload)
    assert header["metric_max"]["degree"] == 0
    assert header["metric_max"]["pagerank"] == 1.0


def test_artifact_queue_persists_the_viewers_authority_identity(
    db_session: Session, project: Project, graph: Graph, monkeypatch
) -> None:
    from backend.core.network.projections.binary import requests

    monkeypatch.setattr(requests, "enqueue_asset_execution", lambda *args, **kwargs: None)
    monkeypatch.setattr(requests, "add_partition_key", lambda *args, **kwargs: None)
    with _as(graph, project):
        expected = projection_artifact_exclusion(db_session, projection=graph.projection)
        request = requests.enqueue_network_graph_artifact_request(
            db_session,
            project=project,
            projection=graph.projection,
            variant="full",
            include_labels=True,
            color_property=None,
            space="projection",
            max_nodes=None,
            max_edges=None,
            bbox=None,
            filters=None,
        )
        assert request.filters_json["_access_identity"]["token"] == expected.token
        original_id = request.id
    grant_principal(db_session, graph.defined, graph.reader, "staff")
    with _as(graph, project):
        another = requests.enqueue_network_graph_artifact_request(
            db_session,
            project=project,
            projection=graph.projection,
            variant="full",
            include_labels=True,
            color_property=None,
            space="projection",
            max_nodes=None,
            max_edges=None,
            bbox=None,
            filters=None,
        )
        assert another.id != original_id
