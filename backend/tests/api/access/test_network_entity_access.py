"""Network entity reads admit records and fields through canonical access.

Signed in, an entity the caller may not read is a uniform 404 on every route
that names it, and a restricted property is absent until the caller holds its
key. Through a published app, an entity or property restricted only against
public release (``embed``) is withheld from the visitor while members still
read it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _entity(session: Session, project: Project, name: str, **properties: object) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        properties=dict(properties),
        mention_count=1,
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    session.expunge(entity)
    return entity


def _viewer(session: Session, project: Project, user: User) -> None:
    session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key="viewer", tenant_id=None),
        )
    )
    session.commit()


def _grant(session: Session, defined: AthleteKeys, user: User, value: str) -> None:
    grant_principal(session, defined, AccessPrincipal("user", str(user.id)), value)
    session.commit()


def _restrict_property(
    session: Session, defined: AthleteKeys, entity: Entity, name: str, value: str
) -> None:
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys[value]}))})
    )
    with owner_role(session):
        set_rule_properties(
            session,
            entity.project_id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {name: requirement},
        )
    session.commit()


def _detail(client: TestClient, project: Project, entity: Entity):
    return client.get(
        f"/api/network/entity/{entity.id}",
        params={"project_id": str(project.id), "include_metrics": "false"},
    )


def test_a_restricted_entity_is_a_uniform_404_until_the_caller_holds_its_key(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    _viewer(db_session, project, normal_user)
    hidden = _entity(db_session, project, "Hidden Person")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, hidden.id, "staff")
    db_session.commit()
    project_param = {"project_id": str(project.id)}
    as_of = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()

    open_entity = _entity(db_session, project, "Open Person")
    assert _detail(user_client, project, open_entity).status_code == 200
    refused = _detail(user_client, project, hidden)
    assert refused.status_code == 404
    assert refused.json() == {"detail": "Entity not found"}
    snapshot = user_client.get(
        f"/api/network/entity/{hidden.id}/timeseries-snapshot",
        params={**project_param, "as_of": as_of},
    )
    assert snapshot.status_code == 404
    brief = user_client.get(f"/api/network/entity/{hidden.id}/brief", params=project_param)
    assert brief.status_code == 404
    neighbors = user_client.get(f"/api/network/neighbors/{hidden.id}", params=project_param)
    assert neighbors.status_code == 404

    _grant(db_session, defined, normal_user, "staff")
    allowed = _detail(user_client, project, hidden)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["canonical_name"] == "Hidden Person"
    snapshot = user_client.get(
        f"/api/network/entity/{hidden.id}/timeseries-snapshot",
        params={**project_param, "as_of": as_of},
    )
    assert snapshot.status_code == 200, snapshot.text


def test_a_restricted_property_is_absent_until_the_caller_holds_its_key(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    _viewer(db_session, project, normal_user)
    entity = _entity(db_session, project, "Salaried Person", role="analyst", salary=120)
    defined = define_dimension(db_session, project, "pay", ["hr"])
    _restrict_property(db_session, defined, entity, "salary", "hr")

    before = _detail(user_client, project, entity)
    assert before.status_code == 200, before.text
    assert before.json()["properties"] == {"role": "analyst"}
    assert "120" not in before.text

    _grant(db_session, defined, normal_user, "hr")
    after = _detail(user_client, project, entity)
    assert after.json()["properties"] == {"role": "analyst", "salary": 120}


def test_an_embed_restriction_withholds_the_entity_and_its_fields_only_from_the_public(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    withheld = _entity(db_session, project, "Internal Person")
    partial = _entity(db_session, project, "Partly Public", region="west", phone="555-0100")
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", withheld.id, "embed", "public")
    restrict_operation(
        db_session, defined, "entity", partial.id, "embed", "public", property_name="phone"
    )
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    base = f"/api/public-apps/{token}/network"

    refused = visitor.get(f"{base}/entity/{withheld.id}")
    assert refused.status_code == 404
    assert refused.json() == {"detail": "Not found"}
    assert visitor.get(f"{base}/entity/{withheld.id}/brief").status_code == 404
    assert _detail(publisher, project, withheld).status_code == 200

    public = visitor.get(f"{base}/entity/{partial.id}")
    assert public.status_code == 200, public.text
    assert public.json()["properties"] == {"region": "west"}
    assert "555-0100" not in public.text
    member = _detail(publisher, project, partial)
    assert member.json()["properties"] == {"region": "west", "phone": "555-0100"}
