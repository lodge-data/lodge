"""Typed repair refreshes rendered properties while retaining unchanged topology."""

import pytest
from sqlalchemy import update
from sqlmodel import Session

from backend.core.network.projections.binary import cache, cache_full
from backend.core.network.projections.binary.cache import _store_keyed_artifact_metadata
from backend.core.network.projections.binary.cache_full import ensure_network_graph_binary_artifact
from backend.core.network.projections.binary.exclusion import NO_EXCLUSION
from backend.core.network.projections.binary.matching import _artifact_matches_projection
from backend.core.network.projections.binary.property_revision import (
    PROPERTY_REVISION_KEY,
    property_revision,
)
from backend.core.network.projections.binary.requests import enqueue_network_graph_artifact_request
from backend.core.network.projections.contracts import NETWORK_GRAPH_LAYOUT_ALGORITHM
from backend.core.network.projections.materialization_closeout import (
    materialize_committed_network_graph_projection,
)
from backend.core.network.projections.signature import network_graph_signature
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.property_values.entity_bulk import (
    sync_existing_entity_property_values,
)
from backend.tests.unit.network.test_network_graph_binary_space_builders import _header, _read_float32


class Storage:
    def __init__(self):
        self.objects = {}
        self.puts = 0

    def put(self, key, data, content_type=None):
        self.objects[key] = data.read() if hasattr(data, "read") else data
        self.puts += 1

    def get(self, key):
        return self.objects[key]

    def stored_size(self, key):
        return len(self.objects[key])

    def delete(self, key):
        self.objects.pop(key, None)


def _seed_colored_projection(s, project):
    """One scored facility, its stale typed value and a built projection."""
    scope = {"tenant_id": project.tenant_id, "project_id": project.id}
    s.add(
        EntityTypeDefinition(
            **scope,
            name="facility",
            display_name="Facility",
            properties=[{"name": "score", "type": "number"}],
        )
    )
    s.add(OntologyPropertyDefinition(**scope, name="score", value_type="number"))
    entity = Entity(**scope, entity_type="facility", canonical_name="One", properties={"score": 20})
    s.add(entity)
    s.flush()
    s.add(
        OntologyPropertyValue(
            **scope,
            entity_id=entity.id,
            target_kind="entity",
            property_name="score",
            value_type="number",
            raw_text="10",
            value_text="10",
            value_number=10,
            parse_status="parsed",
        )
    )
    s.commit()
    signature = network_graph_signature(s, **scope)
    projection = NetworkGraphProjection(
        **scope,
        graph_signature=signature,
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        node_count=1,
        edge_count=0,
        community_count=1,
        metadata_json={
            "relationship_pair_count": 0,
            PROPERTY_REVISION_KEY: "built",
        },
    )
    s.add(projection)
    s.flush()
    s.add(
        NetworkGraphProjectionNode(
            **scope, projection_id=projection.id, entity_id=entity.id, x=0, y=0, lod_rank=0
        )
    )
    s.commit()
    return scope, entity, projection, signature


@pytest.mark.parametrize("window", [False, True])
def test_real_typed_repair_refreshes_color_without_rebuilding_topology(
    db_session, project, monkeypatch, window
):
    s = db_session
    scope, entity, projection, signature = _seed_colored_projection(s, project)
    store = Storage()
    monkeypatch.setattr(cache, "get_object_storage", lambda: store)
    monkeypatch.setattr(cache_full, "get_object_storage", lambda: store)

    def render(projection):
        args = dict(
            projection=projection,
            include_labels=False,
            color_property="score",
            exclusion=NO_EXCLUSION,
        )
        if window:
            return cache.ensure_network_graph_binary_window_artifact(
                s, **args, max_nodes=100, max_edges=100
            )
        return ensure_network_graph_binary_artifact(s, **args, storage=store)

    first, artifact = render(projection)
    s.commit()
    first_values = _read_float32(first, _header(first), "node_color_value")
    # The repair declares nothing: the typed value table records the change.
    changed = sync_existing_entity_property_values(s, **scope, entity_ids=[entity.id])
    s.commit()
    assert changed == 1
    assert network_graph_signature(s, **scope) == signature
    refreshed = materialize_committed_network_graph_projection(s, **scope)
    s.commit()
    assert refreshed.id == projection.id
    assert refreshed.graph_signature == signature
    assert property_revision(refreshed) != artifact[PROPERTY_REVISION_KEY]
    cached, again = render(refreshed)
    s.commit()
    assert _read_float32(cached, _header(cached), "node_color_value") == [20.0]
    assert first_values == [10.0]
    puts = store.puts
    same, third = render(refreshed)
    assert same == cached and third["blob_key"] == again["blob_key"] and store.puts == puts
    legacy = dict(again)
    legacy.pop(PROPERTY_REVISION_KEY)
    assert not _artifact_matches_projection(
        legacy, refreshed, include_labels=False, color_property="score", exclusion=NO_EXCLUSION
    )
    # A second connection publishes a newer refresh while this reader retains
    # its old identity-map snapshot. The metadata lock must reject old output.
    s.commit()
    with Session(s.get_bind()) as concurrent:
        concurrent.execute(
            update(NetworkGraphProjection)
            .where(NetworkGraphProjection.id == refreshed.id)
            .values(
                metadata_json={
                    **refreshed.metadata_json,
                    PROPERTY_REVISION_KEY: "concurrent-refresh",
                }
            )
        )
        concurrent.commit()
    with pytest.raises(ValueError, match="properties changed"):
        _store_keyed_artifact_metadata(
            s,
            projection=refreshed,
            block_key="binary_render_colors",
            entry_key="old",
            artifact=again,
            storage=store,
            max_entries=10,
        )


def test_colored_request_revision_is_part_of_durable_identity(db_session, project, monkeypatch):
    from backend.core.network.projections.binary import requests

    monkeypatch.setattr(requests, "enqueue_asset_execution", lambda *a, **kw: None)
    s = db_session
    projection = NetworkGraphProjection(
        project_id=project.id,
        tenant_id=project.tenant_id,
        graph_signature="unchanged",
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        metadata_json={PROPERTY_REVISION_KEY: "one"},
    )
    s.add(projection)
    s.commit()

    def enqueue(color):
        return enqueue_network_graph_artifact_request(
            s,
            project=project,
            projection=projection,
            variant="full",
            include_labels=False,
            color_property=color,
            space="projection",
            max_nodes=None,
            max_edges=None,
            bbox=None,
            filters=None,
        )

    first = enqueue("score")
    plain = enqueue(None)
    assert enqueue("score").id == first.id
    projection.metadata_json = {PROPERTY_REVISION_KEY: "two"}
    s.add(projection)
    s.flush()
    second = enqueue("score")
    assert second.id != first.id and second.projection_signature != first.projection_signature
    assert enqueue(None).id == plain.id


def test_property_filtered_windows_require_the_same_refresh_revision():
    from types import SimpleNamespace

    from backend.core.network.projections.binary.constants import NETWORK_GRAPH_BINARY_FORMAT
    from backend.core.network.projections.binary.keys import _window_memory_cache_key
    from backend.core.network.projections.binary.matching import _window_artifact_matches_projection
    from backend.core.network.projections.binary.property_revision import artifact_request_signature
    from backend.core.network.projections.binary.window_filters import GeoWindowFilters

    projection = SimpleNamespace(
        id="projection",
        graph_signature="same",
        layout_algorithm="layout",
        metadata_json={PROPERTY_REVISION_KEY: "one"},
    )
    filters = GeoWindowFilters(prop=("score:gt:15",))
    args = dict(max_nodes=10, max_edges=10, include_labels=False, filters=filters)
    artifact = dict(
        format=NETWORK_GRAPH_BINARY_FORMAT,
        graph_signature="same",
        layout_algorithm="layout",
        filters_token=filters.cache_token(),
        node_id_encoding="uuid16",
        blob_key="blob",
        node_count=1,
        edge_count=0,
        max_nodes=10,
        max_edges=10,
        include_labels=False,
    )
    assert not _window_artifact_matches_projection(
        artifact, projection, exclusion=NO_EXCLUSION, **args
    )
    artifact[PROPERTY_REVISION_KEY] = "one"
    assert _window_artifact_matches_projection(artifact, projection, exclusion=NO_EXCLUSION, **args)
    key = _window_memory_cache_key(projection, exclusion_token="", **args)
    signature = artifact_request_signature(projection, None, filters)
    projection.metadata_json = {PROPERTY_REVISION_KEY: "two"}
    assert not _window_artifact_matches_projection(
        artifact, projection, exclusion=NO_EXCLUSION, **args
    )
    assert _window_memory_cache_key(projection, exclusion_token="", **args) != key
    assert artifact_request_signature(projection, None, filters) != signature


def test_worker_rejects_old_colored_request_after_refresh(db_session, project, monkeypatch):
    from types import SimpleNamespace

    from backend.core.network.projections.binary import requests
    from backend.modules.asset_graph.assets.network_graph_binary_artifact import (
        materialize_network_graph_binary_artifact,
    )

    monkeypatch.setattr(requests, "enqueue_asset_execution", lambda *a, **kw: None)
    projection = NetworkGraphProjection(
        project_id=project.id,
        tenant_id=project.tenant_id,
        graph_signature="same",
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        metadata_json={PROPERTY_REVISION_KEY: "before"},
    )
    db_session.add(projection)
    db_session.commit()
    request = enqueue_network_graph_artifact_request(
        db_session,
        project=project,
        projection=projection,
        variant="full",
        include_labels=False,
        color_property="score",
        space="projection",
        max_nodes=None,
        max_edges=None,
        bbox=None,
        filters=None,
    )
    db_session.commit()
    projection.metadata_json = {PROPERTY_REVISION_KEY: "after"}
    db_session.add(projection)
    db_session.commit()
    with pytest.raises(ValueError, match="obsolete projection"):
        materialize_network_graph_binary_artifact(
            context=SimpleNamespace(session=db_session, partition_key=str(request.id))
        )
    assert request.status == "queued"
