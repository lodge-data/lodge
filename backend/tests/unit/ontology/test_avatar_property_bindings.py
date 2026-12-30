"""Avatar property resolution must see time-series-mapped entities.

Time-series tabular mappings defer profile consolidation, so their static
property values live on ``entities.properties`` and never reach
``OntologyPropertyValue``. ``bound_image_urls`` read only OPV, which meant a
type could bind ``headshot_url``, every entity could carry one, and every
avatar stayed blank.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, list_project_assets
from backend.modules.assets.avatar_bindings import bound_image_urls

pytestmark = pytest.mark.integration

IMG = "https://images.example.com/headshot.jpeg"


def _athlete_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="athlete",
            display_name="Athlete",
            avatar_property="headshot_url",
        )
    )
    session.commit()


def _entity(session: Session, project: Project, *, properties: dict) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete",
        canonical_name="Test Athlete",
        properties=properties,
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def test_falls_back_to_entity_properties_json(db_session, project) -> None:
    _athlete_type(db_session, project)
    entity = _entity(db_session, project, properties={"headshot_url": IMG})

    resolved = bound_image_urls(db_session, project.id, [entity.id])

    assert resolved == {entity.id: IMG}


def test_property_value_row_wins_over_properties_json(db_session, project) -> None:
    """OPV is the consolidated read model; when it exists it is authoritative."""
    _athlete_type(db_session, project)
    entity = _entity(
        db_session, project, properties={"headshot_url": "https://stale.example/old.png"}
    )
    db_session.add(
        OntologyPropertyValue(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            property_name="headshot_url",
            value_text=IMG,
            raw_text=IMG,
            target_kind="entity",
        )
    )
    db_session.commit()

    resolved = bound_image_urls(db_session, project.id, [entity.id])

    assert resolved == {entity.id: IMG}


def test_non_url_property_values_are_ignored(db_session, project) -> None:
    """A non-URL in the bound property must not become a fetch target."""
    _athlete_type(db_session, project)
    entity = _entity(db_session, project, properties={"headshot_url": "not a url"})

    assert bound_image_urls(db_session, project.id, [entity.id]) == {}


def test_workspace_listing_applies_property_bound_avatar(db_session, project) -> None:
    _athlete_type(db_session, project)
    entity = _entity(db_session, project, properties={"headshot_url": IMG})

    rows = list_project_assets(db_session, project.id, kinds=[AssetKind.ENTITY])

    assert len(rows) == 1
    assert rows[0].avatar_url == f"/api/assets/entity/{entity.id}/avatar"


def test_entity_lists_carry_a_bound_picture_nobody_has_opened_yet(
    db_session, project, admin_client
) -> None:
    _athlete_type(db_session, project)
    pictured = _entity(db_session, project, properties={"headshot_url": IMG})
    plain = _entity(db_session, project, properties={})
    urls = {str(pictured.id): f"/api/assets/entity/{pictured.id}/avatar", str(plain.id): None}

    for view in ("full", "summary"):
        response = admin_client.get(
            "/api/ontology/entities", params={"project_id": str(project.id), "view": view}
        )
        assert response.status_code == 200, response.text
        body = response.json()
        rows = body if isinstance(body, list) else body.get("items") or body["entities"]
        assert {row["id"]: row["avatar_url"] for row in rows} == urls
