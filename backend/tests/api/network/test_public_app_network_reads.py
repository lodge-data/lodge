"""A published app's map and graph reads: served from its project, redacted, read-only."""

from __future__ import annotations

import base64
import json
import tempfile
import uuid
from collections.abc import Callable, Iterator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

import backend.api.public_apps.realtime as public_realtime
from backend.api.public_apps.network import PUBLIC_GRAPH_RESTRICTED
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections.binary import ensure_network_graph_binary_artifact
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.tests.api.apps.test_asset_avatar_upload import PNG
from backend.tests.api.modeling.test_public_app_serving import (
    _app_workspace,
    _entity,
    _other_project,
    _publish,
)
from backend.tests.api.network.test_network_graph_color_properties_api import _seed
from backend.tests.integration.network.test_graph_record_restrictions import (
    _NON_GRAPH_ASSETS,
    _classification_rule,
    _contribute,
    _hold,
)
from backend.tests.support.guest_access import (
    define_dimension,
    owner_role,
    restrict_entity,
    restrict_operation,
    restrict_record,
)
from backend.tests.support.protected_values import protect_property

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def avatar_storage() -> Iterator[TenantScopedBackend]:
    """One store for the avatar upload and the avatar read."""

    with tempfile.TemporaryDirectory() as tmp:
        backend = TenantScopedBackend(
            LocalFilesystemBackend(tmp, signing_secret="test-signing-secret-32-chars")
        )
        with (
            patch("backend.modules.assets.avatars.get_object_storage", return_value=backend),
            patch("backend.api.assets.avatars.get_object_storage", return_value=backend),
        ):
            yield backend


def _withhold_from_public(session: Session, project: Project, entity: Entity) -> None:
    """Restrict ``entity`` against public release only; members still read it."""

    defined = define_dimension(session, project, f"release-{uuid.uuid4().hex[:6]}", ["public"])
    restrict_operation(session, defined, "entity", entity.id, "embed", "public")
    session.commit()


def _token(publisher: TestClient, project: Project) -> str:
    return _publish(publisher, _app_workspace(publisher, project))["token"]


def test_the_manifest_maps_every_signed_in_read_onto_its_public_path(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    token = _token(publisher, project)
    routes = visitor.get(f"/api/public-apps/{token}").json()["routes"]
    for expected in (
        {
            "method": "GET",
            "path": "/network/entity-scores",
            "source_path": "/network/entity-scores",
        },
        {
            "method": "GET",
            "path": "/network/basemap/{style}/config",
            "source_path": "/network/basemap/{project_id}/{style}/config",
        },
        {
            "method": "GET",
            "path": "/ontology/effective",
            "source_path": "/projects/{project_id}/ontology/effective",
        },
        {
            "method": "GET",
            "path": "/realtime/operational-map/events",
            "source_path": "/realtime/projects/{project_id}/operational-map/events",
        },
        {
            "method": "POST",
            "path": "/network/geo/object-states",
            "source_path": "/network/geo/object-states",
        },
    ):
        assert expected in routes, expected


def test_entity_reads_of_the_network_surface_are_served_and_redacted(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    open_entity = _entity(db_session, project, "Open Person")
    open_entity.source_documents = [str(uuid.uuid4())]
    db_session.add(open_entity)
    db_session.commit()
    marked = _entity(db_session, project, "Marked Person")
    _withhold_from_public(db_session, project, marked)
    foreign = _entity(db_session, _other_project(db_session, admin_user), "Foreign Person")
    token = _token(publisher, project)
    base = f"/api/public-apps/{token}/network"

    scores = visitor.get(f"{base}/entity-scores")
    assert scores.status_code == 200, scores.text
    assert str(marked.id) not in scores.text
    assert scores.headers["cache-control"].startswith("public, max-age=")

    detail = visitor.get(f"{base}/entity/{open_entity.id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["canonical_name"] == "Open Person"
    assert not {"source_documents", "profile", "proposal_counts"} & detail.json().keys()
    member_detail = publisher.get(
        f"/api/network/entity/{open_entity.id}", params={"project_id": str(project.id)}
    )
    assert member_detail.status_code == 200, member_detail.text
    assert member_detail.json()["source_documents"] == open_entity.source_documents
    brief = visitor.get(f"{base}/entity/{open_entity.id}/brief")
    assert brief.status_code == 200, brief.text

    for entity in (marked, foreign):
        for path in (f"/entity/{entity.id}", f"/entity/{entity.id}/brief"):
            refused = visitor.get(base + path)
            assert refused.status_code == 404, (path, refused.text)
            assert refused.json() == {"detail": "Not found"}
    # Withheld from the public only: members still read it.
    signed_in = publisher.get(
        f"/api/network/entity/{marked.id}", params={"project_id": str(project.id)}
    )
    assert signed_in.status_code == 200, signed_in.text

    found = visitor.get(f"{base}/search", params={"q": "Person"})
    assert found.status_code == 200, found.text
    names = {row["canonical_name"] for row in found.json()["results"]}
    assert names == {"Open Person"}

    # A project the app does not read is refused as a missing project is.
    smuggled = visitor.get(
        f"{base}/search", params={"q": "Person", "project_id": str(foreign.project_id)}
    )
    assert (smuggled.status_code, smuggled.json()) == (404, {"detail": "Not found"})


def test_the_packed_graph_is_served_only_while_the_project_has_no_access_tuple(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    projection = _seed(db_session, project)
    ensure_network_graph_binary_artifact(db_session, projection=projection, include_labels=False)
    ensure_network_graph_binary_artifact(
        db_session, projection=projection, include_labels=False, color_property="tier"
    )
    db_session.commit()
    token = _token(publisher, project)
    url = f"/api/public-apps/{token}/network/graph/binary"

    member = publisher.get("/api/network/graph/binary", params={"project_id": str(project.id)})
    public = visitor.get(url)
    assert public.status_code == 200, public.text
    assert public.content == member.content
    assert public.headers["etag"] == member.headers["etag"]
    assert visitor.get(url, headers={"If-None-Match": public.headers["etag"]}).status_code == 304
    assert visitor.get(url, params={"color_property": "tier"}).status_code == 200

    facilities = {
        entity.canonical_name: entity
        for entity in db_session.query(Entity).filter(Entity.project_id == project.id)
    }
    # An entity restricted only against public release stays in the shared
    # artifact members read, so the public is refused the artifact.
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(
        db_session, defined, "entity", facilities["Huntsville Plant"].id, "embed", "public"
    )
    db_session.commit()
    for params in ({}, {"color_property": "tier"}):
        refused = visitor.get(url, params=params)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == PUBLIC_GRAPH_RESTRICTED
        assert refused.headers["cache-control"] == "no-store"
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        ensure_network_graph_binary_artifact(
            db_session, projection=projection, include_labels=False
        )
    db_session.commit()
    assert (
        publisher.get(
            "/api/network/graph/binary", params={"project_id": str(project.id)}
        ).status_code
        == 200
    )


def test_a_read_restriction_also_refuses_the_public_packed_graph(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    projection = _seed(db_session, project)
    ensure_network_graph_binary_artifact(db_session, projection=projection, include_labels=False)
    db_session.commit()
    token = _token(publisher, project)
    url = f"/api/public-apps/{token}/network/graph/binary"
    assert visitor.get(url).status_code == 200

    seattle = (
        db_session.query(Entity)
        .filter(Entity.project_id == project.id, Entity.canonical_name == "Seattle Depot")
        .one()
    )
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, seattle.id, "staff")
    db_session.commit()

    refused = visitor.get(url)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == PUBLIC_GRAPH_RESTRICTED


def _facilities(session: Session, project: Project) -> dict[str, uuid.UUID]:
    return {
        entity.canonical_name: entity.id
        for entity in session.query(Entity).filter(Entity.project_id == project.id)
    }


def _supplies(session: Session, project: Project) -> uuid.UUID:
    return (
        session.query(EntityRelationship)
        .filter(EntityRelationship.project_id == project.id)
        .one()
        .id
    )


def _restrict_through_lineage(session: Session, project: Project) -> None:
    defined = define_dimension(session, project, "team", ["staff"])
    huntsville = _facilities(session, project)["Huntsville Plant"]
    _contribute(session, defined, "lineage", AssetKind.ENTITY, huntsville, uuid.uuid4(), "staff")


def _restrict_relationship(session: Session, project: Project) -> None:
    defined = define_dimension(session, project, "team", ["staff"])
    restrict_record(session, defined, "entity_relationships", _supplies(session, project), "staff")
    session.commit()


def _protect_tier(session: Session, project: Project) -> None:
    defined = define_dimension(session, project, "team", ["staff"])
    protect_property(
        session, defined, _facilities(session, project)["Seattle Depot"], "tier", "staff"
    )
    session.commit()


def _enable_classification(session: Session, project: Project) -> None:
    # Applied: a pending rule holds the project's records, the app among them,
    # so its link is refused before any graph read.
    _classification_rule(session, project, applied=True)


def _hold_a_facility(session: Session, project: Project) -> None:
    _hold(session, project, _facilities(session, project)["Seattle Depot"])


@pytest.mark.parametrize(
    "restrict",
    [
        _restrict_through_lineage,
        _restrict_relationship,
        _protect_tier,
        _enable_classification,
        _hold_a_facility,
    ],
    ids=["lineage", "relationship", "protected_property", "classification_rule", "hold"],
)
def test_every_way_of_restricting_a_graph_record_refuses_the_public_packed_graph(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    restrict: Callable[[Session, Project], None],
) -> None:
    projection = _seed(db_session, project)
    ensure_network_graph_binary_artifact(db_session, projection=projection, include_labels=False)
    ensure_network_graph_binary_artifact(
        db_session, projection=projection, include_labels=False, color_property="tier"
    )
    db_session.commit()
    token = _token(publisher, project)
    url = f"/api/public-apps/{token}/network/graph/binary"
    assert visitor.get(url).status_code == 200

    restrict(db_session, project)

    for params in ({}, {"color_property": "tier"}):
        refused = visitor.get(url, params=params)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == PUBLIC_GRAPH_RESTRICTED
        assert refused.headers["cache-control"] == "no-store"


def test_restrictions_off_the_graph_and_reopened_records_serve_the_public_packed_graph(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    projection = _seed(db_session, project)
    projection_id = projection.id
    token = _token(publisher, project)
    url = f"/api/public-apps/{token}/network/graph/binary"
    facilities = _facilities(db_session, project)
    relationship = _supplies(db_session, project)
    defined = define_dimension(db_session, project, "team", ["staff"])

    # Restrict a facility and the relationship: the public is refused.
    restrict_entity(db_session, defined, facilities["Huntsville Plant"], "staff")
    restrict_record(db_session, defined, "entity_relationships", relationship, "staff")
    # Restrict a file, a document, a table and a pipeline of the same project.
    for table, create in _NON_GRAPH_ASSETS.items():
        restrict_record(db_session, defined, table, create(db_session, project), "staff")
    db_session.commit()
    refused = visitor.get(url)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == PUBLIC_GRAPH_RESTRICTED

    # Open both graph records again. Their tuples stay interned, so the project
    # still "has access tuples"; only the other assets remain restricted.
    with owner_role(db_session):
        for table, record in (
            ("entities", facilities["Huntsville Plant"]),
            ("entity_relationships", relationship),
        ):
            db_session.execute(
                text(f"UPDATE {table} SET own_access_tuple_id = NULL WHERE id = :id"),
                {"id": record},
            )
    db_session.commit()
    assert db_session.execute(
        text("SELECT lodge_project_has_access_tuples(:p)"), {"p": project.id}
    ).scalar_one()

    projection = db_session.get(type(projection), projection_id)
    assert projection is not None
    ensure_network_graph_binary_artifact(db_session, projection=projection, include_labels=False)
    db_session.commit()
    member = publisher.get("/api/network/graph/binary", params={"project_id": str(project.id)})
    assert member.status_code == 200, member.text
    public = visitor.get(url)
    assert public.status_code == 200, public.text
    assert public.content == member.content
    assert public.headers["etag"] == member.headers["etag"]


def test_a_body_naming_another_project_reads_the_publications(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    mine = _entity(db_session, project, "Mine")
    other = _other_project(db_session, admin_user)
    token = _token(publisher, project)
    url = f"/api/public-apps/{token}/network/geo/object-states"
    own = visitor.post(url, json={"project_id": str(project.id), "entity_ids": [str(mine.id)]})
    assert own.status_code == 200, own.text
    # A project the app does not read is refused exactly as a missing project is.
    for project_id in (other.id, uuid.uuid4()):
        refused = visitor.post(
            url, json={"project_id": str(project_id), "entity_ids": [str(mine.id)]}
        )
        assert (refused.status_code, refused.json()) == (404, {"detail": "Not found"})


def test_the_live_map_stream_is_scoped_bounded_and_never_cached(
    publisher: TestClient,
    visitor: TestClient,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(public_realtime, "PUBLIC_STREAM_SECONDS", 0.0)
    token = _token(publisher, project)
    response = visitor.get(f"/api/public-apps/{token}/realtime/operational-map/events")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store, no-transform"
    assert response.text.startswith("id: ")
    assert "event: ready" in response.text
    bad = visitor.get(
        f"/api/public-apps/{token}/realtime/operational-map/events", params={"after": "nope"}
    )
    assert bad.status_code == 422
    unknown = visitor.get(f"/api/public-apps/exapp_{'0' * 48}/realtime/operational-map/events")
    assert unknown.status_code == 404


def test_type_definitions_are_served_without_the_operations_plane(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    token = _token(publisher, project)
    response = visitor.get(f"/api/public-apps/{token}/admin/entity-types")
    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["name"] for row in rows] == ["facility"]
    assert all(row["operation_types"] == [] for row in rows)
    # Not a visitor's choice.
    again = visitor.get(
        f"/api/public-apps/{token}/admin/entity-types", params={"include_operations": "true"}
    )
    assert again.json() == rows


def test_an_entity_picture_is_served_only_where_the_entity_is(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    avatar_storage: TenantScopedBackend,
) -> None:
    open_entity = _entity(db_session, project, "Pictured")
    marked = _entity(db_session, project, "Pictured And Marked")
    foreign = _entity(db_session, _other_project(db_session, admin_user), "Pictured Elsewhere")
    for entity in (open_entity, marked, foreign):
        uploaded = publisher.post(
            f"/api/assets/entity/{entity.id}/avatar",
            files={"file": ("a.png", PNG, "image/png")},
        )
        assert uploaded.status_code == 200, uploaded.text
    _withhold_from_public(db_session, project, marked)
    token = _token(publisher, project)

    served = visitor.get(f"/api/public-apps/{token}/assets/entity/{open_entity.id}/avatar")
    assert served.status_code == 200, served.text
    assert served.content == PNG
    # The SDK names the project on binary reads; a visitor naming the
    # publication's own project still gets the picture.
    named = visitor.get(
        f"/api/public-apps/{token}/assets/entity/{open_entity.id}/avatar",
        params={"project_id": str(project.id)},
    )
    assert named.status_code == 200, named.text
    for entity in (marked, foreign):
        refused = visitor.get(f"/api/public-apps/{token}/assets/entity/{entity.id}/avatar")
        assert refused.status_code == 404, refused.text


def test_entity_picture_uses_embed_requirements_without_requiring_write(
    publisher, visitor, db_session, project, avatar_storage
):
    from backend.modules.assets import AssetKind
    from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
    from backend.modules.permissions.data_access.tuples import AccessRequirements
    from backend.tests.api.access.test_data_access_operation_writes import _restriction
    from backend.tests.support.database_roles import owner_role

    entity = _entity(db_session, project, "Picture with separate operation restrictions")
    uploaded = publisher.post(
        f"/api/assets/entity/{entity.id}/avatar", files={"file": ("a.png", PNG, "image/png")}
    )
    assert uploaded.status_code == 200, uploaded.text
    key, source = _restriction(db_session, project, entity)
    token = _token(publisher, project)
    url = f"/api/public-apps/{token}/assets/entity/{entity.id}/avatar"
    served = visitor.get(url)
    assert served.status_code == 200, served.text
    assert served.content == PNG
    with owner_role(db_session):
        set_rule_operations(
            db_session,
            project.id,
            AssetKind.ENTITY,
            entity.id,
            source,
            frozenset({"embed"}),
            AccessRequirements(markings=frozenset({key})),
            {},
        )
        db_session.commit()
    refused = visitor.get(url)
    assert refused.status_code == 404, refused.text


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/network/graph/projection/recompute"),
        ("POST", "/network/graph/binary/artifact-requests/{uuid}/retry"),
        ("POST", "/network/graph/binary/artifact-requests/{uuid}/cancel"),
        ("POST", "/network/geo/spatial-clip"),
        ("POST", "/network/geo/space-time-search"),
        ("POST", "/network/geo/geofences"),
        ("POST", "/network/geo/regions/countries/attach"),
        ("POST", "/network/site-models"),
        ("POST", "/network/site-models/{uuid}/reconstruction-revisions"),
        ("POST", "/admin/entity-types"),
        ("PATCH", "/admin/entity-types/{uuid}"),
        ("POST", "/assets/entity/{uuid}/avatar"),
        ("GET", "/network/mappings"),
        ("GET", "/network/workspaces"),
        ("GET", "/auth/me"),
        ("GET", "/assets/document/{uuid}/avatar"),
    ],
)
def test_public_network_routes_refuse_writes_and_unlisted_reads(
    publisher: TestClient,
    visitor: TestClient,
    project: Project,
    method: str,
    path: str,
) -> None:
    token = _token(publisher, project)
    response = visitor.request(
        method, f"/api/public-apps/{token}{path.format(uuid=uuid.uuid4())}", json={}
    )
    assert response.status_code in (404, 405), response.text


def test_public_action_discovery_reports_only_its_publication_scope(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    from backend.tests.support.alert_seed_helpers import operation_type

    entity = _entity(db_session, project, "Map object")
    other = _other_project(db_session, admin_user)
    operation_type(db_session, other, allowed_source_states=[])
    db_session.commit()
    token = _token(publisher, project)
    body = {"project_id": str(project.id), "entity_ids": [str(entity.id)]}
    url = f"/api/public-apps/{token}/network/geo/object-states"
    for refused in (
        visitor.post(url, json={**body, "project_id": str(other.id)}),
        visitor.get(
            url,
            params={
                "q": base64.urlsafe_b64encode(
                    json.dumps({**body, "project_id": str(other.id)}).encode()
                )
                .decode()
                .rstrip("=")
            },
        ),
    ):
        assert (refused.status_code, refused.json()) == (404, {"detail": "Not found"})
    for response in (
        visitor.post(url, params={"actions_only": "true"}, json=body),
        visitor.get(
            url,
            params={
                "actions_only": "true",
                "q": base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip("="),
            },
        ),
    ):
        assert response.status_code == 200, response.text
        assert response.json() == {
            "actionable_entity_ids": [],
            "action_target_entity_ids": {},
            "project_actions_unavailable": True,
        }
