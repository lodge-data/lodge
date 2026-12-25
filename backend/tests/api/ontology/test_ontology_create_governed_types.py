"""Creating entities in a project whose classification rule selects one type.

The selected type is held from every other reader until the governance pass
classifies it, but its create answers 201 with the record. Other types are not
held at all.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.capabilities import KNOWN_CAPABILITIES, Capability
from backend.core.db import session as db_session_module
from backend.models.access.users import User
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.members import ProjectMember
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    AlternativeValues,
    ClassificationRule,
    ClassificationScope,
    ConstantValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
    RecordIdentity,
    RecordSelector,
    RelatedValues,
    RelationshipStep,
    ScopeOption,
)
from backend.modules.permissions.role_definitions import create_role
from backend.tests.integration.access.test_access_rules_engine import _actor, _run
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.http_fixtures import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def governed(
    access_fixture: AccessFixture,
    client: TestClient,
    engine,
    owner_engine,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[AccessFixture, dict[str, str]]]:
    f = access_fixture
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, display_name, status, settings_json, "
                "created_at, updated_at) VALUES (:id, :slug, :slug, :slug, 'active', "
                "'{}'::jsonb, now(), now()) ON CONFLICT DO NOTHING"
            ),
            {"id": f.tenant, "slug": f"access-{f.tenant}"},
        )
    with Session(owner_engine) as owner:
        for name in ("athlete_record", "staff_member"):
            owner.add(
                EntityTypeDefinition(
                    tenant_id=f.tenant,
                    project_id=f.project,
                    name=name,
                    display_name=name,
                    properties=[{"name": "sport", "type": "string", "temporal": False}],
                )
            )
        create_rule(
            owner,
            f.project,
            _actor(f),
            name="Athlete records",
            rule=ClassificationRule(
                selector=RecordSelector(
                    asset_kinds=frozenset({AssetKind.ENTITY}),
                    entity_types=frozenset({"athlete_record"}),
                ),
                scopes=(
                    ClassificationScope(
                        dimension_id=f.dimension,
                        values=AlternativeValues(
                            any_of=(
                                ScopeOption(all_of=(RecordIdentity(),)),
                                ScopeOption(all_of=(ConstantValues(values=("everyone",)),)),
                            )
                        ),
                    ),
                ),
            ),
        )
        actor = owner.get(User, uuid.UUID(f.principal.principal_id))
        assert actor is not None
        actor.is_admin = True
        owner.add(actor)
        owner.commit()
        owner.refresh(actor)
        headers = {"Authorization": "Bearer " + _token_for(actor), "X-Tenant-Id": str(f.tenant)}
    _run(owner_engine)
    monkeypatch.setattr(db_session_module, "_session_factory", lambda: Session(engine))
    yield f, headers
    with owner_engine.begin() as connection:
        for statement in (
            "DELETE FROM access_rules WHERE project_id=:p",
            "DELETE FROM entity_relationships WHERE project_id=:p",
            "DELETE FROM entities WHERE project_id=:p",
            "DELETE FROM entity_type_definitions WHERE project_id=:p",
            "DELETE FROM relationship_type_definitions WHERE project_id=:p",
            "DELETE FROM project_members WHERE project_id=:p",
            "DELETE FROM ontology_projection_runs WHERE project_id=:p",
            "DELETE FROM users WHERE tenant_id=:t AND email LIKE 'writer-%'",
            "DELETE FROM role_definitions WHERE tenant_id=:t AND key LIKE 'writer\\_%'",
        ):
            connection.execute(text(statement), {"p": f.project, "t": f.tenant})


def _holds(owner_engine, project: uuid.UUID) -> set[uuid.UUID]:
    with Session(owner_engine) as session:
        return set(
            session.execute(
                text("SELECT target_id FROM lodge_private.access_record_holds WHERE project_id=:p"),
                {"p": project},
            ).scalars()
        )


@pytest.mark.parametrize("properties", [{}, {"sport": "rowing"}])
def test_creating_each_type_returns_the_record(
    client: TestClient, owner_engine, governed, properties
) -> None:
    f, headers = governed

    staff = client.post(
        "/api/ontology/entities",
        headers=headers,
        json={
            "project_id": str(f.project),
            "entity_type": "staff_member",
            "canonical_name": f"Coach {uuid.uuid4().hex[:6]}",
            "properties": properties,
        },
    )
    athlete = client.post(
        "/api/ontology/entities",
        headers=headers,
        json={
            "project_id": str(f.project),
            "entity_type": "athlete_record",
            "canonical_name": f"Athlete {uuid.uuid4().hex[:6]}",
            "properties": properties,
        },
    )

    assert staff.status_code == 201, staff.text
    assert athlete.status_code == 201, athlete.text
    assert athlete.json()["entity_type"] == "athlete_record"
    assert athlete.json()["properties"] == properties
    held = _holds(owner_engine, f.project)
    assert uuid.UUID(athlete.json()["id"]) in held
    assert uuid.UUID(staff.json()["id"]) not in held
    _run(owner_engine)
    assert _holds(owner_engine, f.project) == set()


def _member_writer(owner_engine, f: AccessFixture) -> dict[str, str]:
    """A project member who may write objects and holds no key authority."""
    with Session(owner_engine) as owner:
        user = User(
            tenant_id=f.tenant,
            email=f"writer-{uuid.uuid4().hex}@example.test",
            display_name="Writer",
            is_active=True,
        )
        owner.add(user)
        owner.flush()
        role = create_role(
            owner,
            tenant_id=f.tenant,
            actor_capabilities=frozenset(KNOWN_CAPABILITIES),
            key=f"writer_{uuid.uuid4().hex[:8]}",
            name="Writer",
            capabilities=[
                Capability.PROJECT_READ,
                Capability.ONTOLOGY_DATA_READ,
                Capability.ONTOLOGY_DATA_WRITE,
                Capability.ASSET_READ_CONTENT,
            ],
        )
        owner.add(ProjectMember(project_id=f.project, user_id=user.id, role_id=role.id))
        # Like a Viewer or Editor, the writer reads every athlete through `everyone`.
        create_rule(
            owner,
            f.project,
            _actor(f),
            name="Writer sees every athlete",
            rule=GrantRule(
                selector=PrincipalSelector(
                    source="direct", principal_kind="user", principal_id=str(user.id)
                ),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension, values=ConstantValues(values=("everyone",))
                    ),
                ),
            ),
        )
        owner.commit()
        owner.refresh(user)
        headers = {"Authorization": "Bearer " + _token_for(user), "X-Tenant-Id": str(f.tenant)}
    _run(owner_engine)
    return headers


def test_member_without_authority_creates_records_but_not_followed_links(
    client: TestClient, owner_engine, governed
) -> None:
    f, _ = governed
    with Session(owner_engine) as owner:
        for name in ("managed_by", "trained_with"):
            owner.add(
                RelationshipTypeDefinition(
                    tenant_id=f.tenant,
                    project_id=f.project,
                    name=name,
                    display_name=name,
                    from_entity_type="athlete_record",
                    to_entity_type="staff_member",
                    cardinality="many_to_many",
                    properties=[],
                )
            )
        create_rule(
            owner,
            f.project,
            _actor(f),
            name="Managers",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(
                                RelationshipStep(
                                    relationship_type="managed_by", direction="incoming"
                                ),
                            ),
                            value=RecordIdentity(),
                        ),
                    ),
                ),
            ),
        )
        owner.commit()
    _run(owner_engine)
    writer = _member_writer(owner_engine, f)

    def create(entity_type: str) -> str:
        response = client.post(
            "/api/ontology/entities",
            headers=writer,
            json={
                "project_id": str(f.project),
                "entity_type": entity_type,
                "canonical_name": f"{entity_type} {uuid.uuid4().hex[:6]}",
            },
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    staff, athlete = create("staff_member"), create("athlete_record")
    _run(owner_engine)

    def link(relationship_type: str):
        return client.post(
            "/api/ontology/relationships",
            headers=writer,
            json={
                "project_id": str(f.project),
                "from_entity_id": athlete,
                "to_entity_id": staff,
                "relationship_type": relationship_type,
            },
        )

    # A followed link would give someone a key: refused with the reason.
    refused = link("managed_by")
    assert refused.status_code == 403, refused.text
    assert "requires current authority" in refused.json()["detail"]
    # A link no rule follows is ordinary content.
    ordinary = link("trained_with")
    assert ordinary.status_code in (200, 201), ordinary.text
