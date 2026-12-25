"""The 3D entity picker uses compact hashes without losing exact-key semantics."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.network import tiles3d
from backend.config import settings
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_values import OntologyPropertyValue
from backend.models.projects.projects import Project
from backend.modules.ontology import property_filters
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.api.network.test_network_tiles3d import (
    _SET,
    _allow_host,
    _base,
    _FakeStorage,
    _source,
)
from backend.tests.support.guest_access import define_dimension, restrict_operation

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def configured_picker(monkeypatch):
    monkeypatch.setitem(
        settings.tiles3d_root_urls, "CITY", "https://tiles.example.com/city/blocks/tileset.json"
    )
    monkeypatch.setitem(
        settings.tiles3d_entity_keys, "CITY", "property:Facility:site_code:lodge_site"
    )
    monkeypatch.setattr(tiles3d, "_cache_backend", lambda: _FakeStorage())
    tiles3d.reset_tiles3d_caches()
    yield
    tiles3d.reset_tiles3d_caches()


def add_entity(session, project, value):
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="Facility",
        canonical_name="Indexed facility",
        properties={},
    )
    session.add(entity)
    session.flush()
    session.add(
        OntologyPropertyValue(
            project_id=project.id,
            tenant_id=project.tenant_id,
            target_kind="entity",
            project_branch_id=entity.project_branch_id,
            entity_id=entity.id,
            property_name="site_code",
            value_type="string",
            raw_text=value,
            value_text=value,
        )
    )
    session.commit()
    return entity


def test_picker_resolves_exact_property_key(
    admin_client: TestClient, db_session: Session, project: Project
):
    _allow_host(db_session, project, "tiles.example.com")
    entity = add_entity(db_session, project, "SITE-42")
    response = admin_client.get(f"{_base(project)}/entity/SITE-42")
    assert response.status_code == 200
    assert response.json() == {"entity_id": str(entity.id)}


def test_picker_rejects_hash_collision(admin_client, db_session, project, monkeypatch):
    _allow_host(db_session, project, "tiles.example.com")
    add_entity(db_session, project, "SITE-42")
    digest = property_filters._text_hash("SITE-42")
    monkeypatch.setattr(property_filters, "_text_hash", lambda _value: digest)
    response = admin_client.get(f"{_base(project)}/entity/OTHER-SITE")
    assert response.status_code == 200
    assert response.json() == {"entity_id": None}


def test_picker_preserves_ambiguity(admin_client, db_session, project):
    _allow_host(db_session, project, "tiles.example.com")
    add_entity(db_session, project, "SITE-42")
    add_entity(db_session, project, "SITE-42")
    response = admin_client.get(f"{_base(project)}/entity/SITE-42")
    assert response.status_code == 200
    assert response.json() == {"entity_id": None}


@pytest.mark.parametrize("branch_view", [False, True])
def test_picker_uses_selected_branch_overlay(admin_client, db_session, project, branch_view):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    _allow_host(db_session, project, "tiles.example.com")
    entity = add_entity(db_session, project, "MAIN")
    inherited = add_entity(db_session, project, "INHERITED")
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Selected")
    sibling = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Sibling")
    db_session.add(branch)
    db_session.add(sibling)
    db_session.commit()
    for overlay_branch, value in [(branch, "SELECTED"), (sibling, "SIBLING")]:
        with selected_branch_scope(overlay_branch.id):
            db_session.add(
                OntologyPropertyValue(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    project_branch_id=overlay_branch.id,
                    entity_id=entity.id,
                    target_kind="entity",
                    property_name="site_code",
                    value_type="string",
                    raw_text=value,
                    value_text=value,
                )
            )
            db_session.commit()
    with selected_branch_scope(branch.id):
        physical_id = str(add_entity(db_session, project, "PHYSICAL").id)
    headers = {"X-Lodge-Branch-Id": str(branch.id)} if branch_view else {}
    for value, expected in [
        ("SELECTED" if branch_view else "MAIN", str(entity.id)),
        ("MAIN" if branch_view else "SELECTED", None),
        ("SIBLING", None),
        ("INHERITED", str(inherited.id)),
        ("PHYSICAL", physical_id if branch_view else None),
    ]:
        response = admin_client.get(f"{_base(project)}/entity/{value}", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json() == {"entity_id": expected}, value


def test_public_picker_does_not_name_an_embed_restricted_entity(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
):
    _allow_host(db_session, project, "tiles.example.com")
    released = add_entity(db_session, project, "SITE-OPEN")
    internal = add_entity(db_session, project, "SITE-INTERNAL")
    keyed = add_entity(db_session, project, "SITE-KEYED")
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", internal.id, "embed", "public")
    restrict_operation(
        db_session, defined, "entity", keyed.id, "embed", "public", property_name="site_code"
    )
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    public_base = f"/api/public-apps/{token}/network/tiles3d/{_SET}/{_source()}/entity"

    def picked(client: TestClient, base: str, key: str):
        response = client.get(f"{base}/{key}")
        assert response.status_code == 200, response.text
        return response.json()["entity_id"]

    assert picked(visitor, public_base, "SITE-OPEN") == str(released.id)
    assert picked(visitor, public_base, "SITE-INTERNAL") is None
    assert picked(visitor, public_base, "SITE-KEYED") is None, (
        "the key property is withheld from public release, so it cannot name the entity"
    )
    signed_in = f"{_base(project)}/entity"
    assert picked(publisher, signed_in, "SITE-INTERNAL") == str(internal.id)
    assert picked(publisher, signed_in, "SITE-KEYED") == str(keyed.id)
