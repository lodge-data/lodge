"""The shape-types read names the types the structures route draws."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.support.geo_seed_helpers import bind_facility_type

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

GEOMETRY_PROPERTIES = [{"name": "footprint", "type": "geometry", "temporal": False}]


def test_signed_in_and_public_reads_name_the_drawable_shape_types(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    bind_facility_type(
        db_session,
        project,
        name="parcel",
        geo_binding={"kind": "wkt", "geometry_property": "footprint"},
        properties=GEOMETRY_PROPERTIES,
    )
    bind_facility_type(
        db_session,
        project,
        name="road",
        geo_binding={"kind": "geojson", "geometry_property": "footprint"},
        properties=GEOMETRY_PROPERTIES,
    )
    # Opted out: its geometry is a footprint the map shows another way.
    bind_facility_type(
        db_session,
        project,
        name="footprint",
        geo_binding={"kind": "wkt", "geometry_property": "footprint", "draw_shape": False},
        properties=GEOMETRY_PROPERTIES,
    )
    # A lat/lon type is a mark, never a shape.
    bind_facility_type(db_session, project, name="truck")
    db_session.commit()
    params = {"project_id": str(project.id)}

    signed_in = publisher.get("/api/network/geo/shape-types", params=params)
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json() == {"entity_types": ["geofence", "route", "parcel", "road"]}

    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    public = visitor.get(f"/api/public-apps/{token}/network/geo/shape-types")
    assert public.status_code == 200, public.text
    assert public.json() == signed_in.json()


def test_a_project_with_no_bindings_still_names_fences_and_routes(
    publisher: TestClient, project: Project
) -> None:
    response = publisher.get(
        "/api/network/geo/shape-types", params={"project_id": str(project.id)}
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"entity_types": ["geofence", "route"]}
