"""Geographic metadata never counts hidden or aggregate-refused unplaced records."""

import pytest

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.network.projections import materialize_network_graph_projection
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)
from backend.tests.support.http_fixtures import _token_for
from backend.tests.unit.network.test_network_graph_binary_geo_window import _CountingStorage
from backend.tests.unit.network.test_network_graph_binary_space_builders import _header
from backend.tests.unit.network.test_network_graph_geo_projection import geo_project as geo_project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class _ServingStorage(_CountingStorage):
    def put(self, key, data, content_type=None):
        super().put(key, data.read() if hasattr(data, "read") else data, content_type)

    def exists(self, key):
        return key in self.objects

    def download_to(self, key, destination):
        data = self.get(key)
        destination.write(data)
        return len(data)


@pytest.fixture
def storage(monkeypatch):
    from backend.core.network.projections.binary import cache, constants

    storage = _ServingStorage()
    monkeypatch.setattr(cache, "get_object_storage", lambda: storage)
    monkeypatch.setattr(
        "backend.api.network.graph_binary_helpers.get_object_storage", lambda: storage
    )
    monkeypatch.setattr(
        "backend.api.network.graph_binary_route.get_object_storage", lambda: storage
    )
    constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()
    yield storage
    constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()


@pytest.mark.parametrize("operation", ["read", "aggregate"])
def test_geo_http_totals_do_not_reveal_a_refused_unplaceable_record(
    db_session, project, member, geo_project, client, monkeypatch, operation
):
    hidden = geo_project["nowhere"].id
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    assert projection.geo_unplaceable_count == 1
    keys = define_dimension(db_session, project, "map-counts", ["staff"])
    if operation == "read":
        restrict_entity(db_session, keys, hidden, "staff")
    else:
        restrict_operation(db_session, keys, "entity", hidden, "aggregate", "staff")
    db_session.commit()
    monkeypatch.setattr(
        "backend.api.network.geo._projection_status",
        lambda *args, **kwargs: (projection, "fresh", projection.graph_signature),
    )
    monkeypatch.setattr(
        "backend.api.network.geo.refresh_geo_placement_for_read", lambda *a, **k: None
    )
    client.headers.update(
        {"Authorization": f"Bearer {_token_for(member)}", "X-Tenant-Id": str(project.tenant_id)}
    )
    response = client.get(
        "/api/network/graph", params={"project_id": str(project.id), "space": "lnglat"}
    )
    assert response.status_code == 200, response.text
    counts = response.json()["meta"]["geo_placement"]
    assert counts["placed_nodes"] == 2
    assert counts["unplaceable_nodes"] == 0

    grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "staff")
    db_session.commit()
    entitled = client.get(
        "/api/network/graph", params={"project_id": str(project.id), "space": "lnglat"}
    )
    assert entitled.status_code == 200, entitled.text
    assert entitled.json()["meta"]["geo_placement"]["unplaceable_nodes"] == 1


@pytest.mark.parametrize("operation", ["read", "aggregate"])
def test_geo_binary_http_counts_do_not_reveal_refused_records(
    db_session, project, member, geo_project, client, monkeypatch, storage, operation
):
    restricted_ids = [geo_project["dallas"].id, geo_project["nowhere"].id]
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    keys = define_dimension(db_session, project, "binary-map-counts", ["staff"])
    for identifier in restricted_ids:
        if operation == "read":
            restrict_entity(db_session, keys, identifier, "staff")
        else:
            restrict_operation(db_session, keys, "entity", identifier, "aggregate", "staff")
    db_session.commit()
    monkeypatch.setattr(
        "backend.api.network.graph_binary_geo._projection_status",
        lambda *args, **kwargs: (projection, "fresh", projection.graph_signature),
    )
    client.headers.update(
        {"Authorization": f"Bearer {_token_for(member)}", "X-Tenant-Id": str(project.tenant_id)}
    )
    response = client.get(
        "/api/network/graph/binary",
        params={
            "project_id": str(project.id),
            "space": "lnglat",
            "min_x": -180,
            "min_y": -85,
            "max_x": 180,
            "max_y": 85,
            "max_nodes": 64,
            "max_edges": 256,
        },
    )
    assert response.status_code == 200, response.text
    header = _header(response.content)
    assert header["geo_placement"] == {"placed": 1, "unplaceable": 0, "by_reason": {}}
    assert header["node_count"] == 1
    assert header["type_counts"] == {"facility": 1}
    assert header["total_node_count"] == 1
    assert header["total_edge_count"] == 0


@pytest.mark.parametrize("operation", ["read", "aggregate", "embed"])
def test_owner_built_binary_color_does_not_reveal_protected_fields(
    db_session, project, member, client, monkeypatch, storage, operation
):
    import uuid

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.network.projections.binary.cache import (
        ensure_network_graph_binary_artifact,
        ensure_network_graph_binary_window_artifact,
    )
    from backend.modules.assets.types import AssetKind
    from backend.modules.permissions.data_access.property_values import set_rule_properties
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
    from backend.tests.support.guest_access import owner_role
    from backend.tests.unit.network.test_network_graph_binary_color_property import _seed

    projection, entities = _seed(db_session, project)
    gold_ids = [entities[name].id for name in ("Huntsville Plant", "Seattle Depot")]
    keys = define_dimension(db_session, project, "packed-colors", ["staff"])
    for identifier in gold_ids:
        if operation == "read":
            with owner_role(db_session):
                set_rule_properties(
                    db_session,
                    project.id,
                    AssetKind.ENTITY,
                    identifier,
                    uuid.uuid4(),
                    {
                        "tier": AccessRequirements(
                            frozenset(
                                {ScopeRequirement(keys.dimension, frozenset({keys.keys["staff"]}))}
                            )
                        )
                    },
                )
        else:
            restrict_operation(
                db_session, keys, "entity", identifier, operation, "staff", property_name="tier"
            )
    grant_principal(db_session, keys, AccessPrincipal("user", str(member.id)), "staff")
    db_session.commit()
    from backend.core.network.projections.binary.builders_full_variants import (
        build_network_graph_binary_artifact_variant_stream,
    )

    with owner_role(db_session), principal_scope(AccessPrincipal("user", str(member.id))):
        streamed = build_network_graph_binary_artifact_variant_stream(
            db_session, projection=projection, include_labels=True, color_property="tier"
        )
        try:
            assert _header(streamed.read())["color_property"]["values"] == ["silver"]
        finally:
            streamed.cleanup()
        payload, _ = ensure_network_graph_binary_window_artifact(
            db_session,
            projection=projection,
            max_nodes=4,
            max_edges=1,
            include_labels=False,
            color_property="tier",
        )
        full, _ = ensure_network_graph_binary_artifact(
            db_session, projection=projection, include_labels=False, color_property="tier"
        )
        assert _header(full)["color_property"]["values"] == ["silver"]
    assert _header(payload)["color_property"]["values"] == ["silver"]
    monkeypatch.setattr(
        "backend.api.network.graph_binary_service._projection_status",
        lambda *a, **k: (projection, "fresh", projection.graph_signature),
    )
    client.headers.update(
        {"Authorization": f"Bearer {_token_for(member)}", "X-Tenant-Id": str(project.tenant_id)}
    )
    response = client.get(
        "/api/network/graph/binary",
        params={
            "project_id": str(project.id),
            "max_nodes": 4,
            "max_edges": 1,
            "color_property": "tier",
        },
    )
    assert response.status_code == 200, response.text
    assert _header(response.content)["color_property"]["values"] == ["silver"]
