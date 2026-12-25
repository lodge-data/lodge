"""Idempotent entity creates keyed by caller-supplied external identifiers."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.modules.api_keys.service import issue_api_key
from backend.modules.ontology.identifier_claims.manual_identifiers import (
    MANUAL_IDENTIFIER_SOURCE,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.permissions.members import add_member
from backend.modules.project_branches.service import create_project_branch
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _seed_types(db_session: Session, project: Project) -> None:
    for name in ("team", "venue"):
        db_session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.title(),
                properties=[
                    {"name": key, "type": "string", "temporal": False}
                    for key in ("conference", "salary", "city")
                ],
            )
        )
    db_session.commit()


def _create(
    client: TestClient,
    project: Project,
    *,
    name: str = "Badgers",
    entity_type: str = "team",
    identifiers: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
    properties: dict[str, Any] | None = None,
) -> Any:
    return client.post(
        "/api/ontology/entities",
        json={
            "project_id": str(project.id),
            "entity_type": entity_type,
            "canonical_name": name,
            "properties": properties or {},
            "identifiers": identifiers
            if identifiers is not None
            else [{"namespace": "espn_team_id", "value": "275"}],
        },
        headers=headers or {},
    )


def _live_entities(db_session: Session, project: Project) -> list[Entity]:
    return list(
        db_session.exec(
            select(Entity)
            .where(Entity.project_id == project.id)
            .execution_options(include_all_project_branches=True)
        )
    )


def test_recreate_returns_the_same_entity_unchanged(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)

    first = _create(admin_client, project, properties={"conference": "Big Ten"})
    assert first.status_code == 201, first.text
    assert first.json()["created"] is True
    again = _create(
        admin_client,
        project,
        name="Renamed",
        properties={"conference": "Changed"},
        identifiers=[{"namespace": "espn_team_id", "value": " 275 "}],
    )
    assert again.status_code == 200, again.text
    assert again.json()["created"] is False
    # Both echoes carry the record's timestamps, and an unchanged re-run keeps them.
    assert first.json()["created_at"] and first.json()["updated_at"]
    assert again.json()["updated_at"] == first.json()["updated_at"]
    assert again.json()["id"] == first.json()["id"]

    [entity] = _live_entities(db_session, project)
    assert entity.canonical_name == "Badgers"
    assert entity.properties == {"conference": "Big Ten"}
    [claim] = db_session.exec(select(EntityIdentifierClaim)).all()
    assert claim.entity_id == entity.id
    assert (claim.namespace_name, claim.normalized_value) == ("espn_team_id", "275")
    assert claim.metadata_json == {"source": MANUAL_IDENTIFIER_SOURCE}
    assert claim.projection_run_id is not None
    # Only the create ran a projection; the match is audited separately.
    assert len(db_session.exec(select(OntologyProjectionRun)).all()) == 1
    events = {
        row.event_type
        for row in db_session.exec(select(AuditLog).where(AuditLog.target_id == str(entity.id)))
    }
    assert events == {"ontology.entity.manual_create", "ontology.entity.manual_create_matched"}
    namespace = db_session.exec(
        select(IdentityNamespace).where(IdentityNamespace.name == "espn_team_id")
    ).one()
    assert namespace.tenant_id == project.tenant_id
    assert namespace.active is True


def test_same_identifier_on_another_type_creates_separately(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    team = _create(admin_client, project)
    venue = _create(admin_client, project, name="Kohl Center", entity_type="venue")
    assert team.status_code == venue.status_code == 201
    assert team.json()["id"] != venue.json()["id"]


def test_identifiers_naming_two_entities_conflict(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    first = _create(
        admin_client, project, identifiers=[{"namespace": "espn_team_id", "value": "1"}]
    )
    second = _create(
        admin_client, project, name="Gophers", identifiers=[{"namespace": "ncaa_id", "value": "2"}]
    )
    response = _create(
        admin_client,
        project,
        identifiers=[
            {"namespace": "espn_team_id", "value": "1"},
            {"namespace": "ncaa_id", "value": "2"},
        ],
    )
    assert response.status_code == 409, response.text
    assert set(response.json()["detail"]["entity_ids"]) == {
        first.json()["id"],
        second.json()["id"],
    }
    assert len(_live_entities(db_session, project)) == 2


def test_archived_entity_and_revoked_claim_do_not_match(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    archived_id = _create(admin_client, project).json()["id"]
    entity = db_session.get(Entity, uuid.UUID(archived_id))
    assert entity is not None
    entity.archived_at = entity.created_at
    db_session.add(entity)
    db_session.commit()
    replacement = _create(admin_client, project)
    assert replacement.status_code == 201
    claim = db_session.exec(
        select(EntityIdentifierClaim).where(
            EntityIdentifierClaim.entity_id == uuid.UUID(replacement.json()["id"])
        )
    ).one()
    claim.revoked_at = claim.created_at
    db_session.add(claim)
    db_session.commit()
    assert _create(admin_client, project).status_code == 201


@pytest.mark.parametrize(
    "identifiers",
    [
        [{"namespace": "Not Snake", "value": "1"}],
        [{"namespace": "espn_team_id", "value": "   "}],
        [{"namespace": "orcid", "value": "not-an-orcid"}],
        [{"namespace": f"ns_{index}", "value": "1"} for index in range(11)],
    ],
)
def test_invalid_identifiers_are_rejected(
    admin_client: TestClient, db_session: Session, project: Project, identifiers: list
) -> None:
    _seed_types(db_session, project)
    response = _create(admin_client, project, identifiers=identifiers)
    assert response.status_code == 422, response.text
    assert _live_entities(db_session, project) == []


def test_inactive_namespace_is_refused(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    db_session.add(
        IdentityNamespace(
            tenant_id=project.tenant_id,
            name="retired_id",
            display_name="Retired",
            active=False,
        )
    )
    db_session.commit()
    response = _create(
        admin_client, project, identifiers=[{"namespace": "retired_id", "value": "1"}]
    )
    assert response.status_code == 422, response.text
    assert "inactive" in response.text


def test_branch_claims_stay_on_the_branch(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _seed_types(db_session, project)
    main_id = _create(admin_client, project).json()["id"]
    branch = create_project_branch(db_session, project=project, name="load", actor_id=admin_user.id)
    db_session.commit()
    on_branch = {"X-Lodge-Branch-Id": str(branch.id)}

    # Main's entity is inherited by the branch, so the branch re-run matches it.
    inherited = _create(admin_client, project, headers=on_branch)
    assert inherited.status_code == 200, inherited.text
    assert inherited.json()["id"] == main_id

    branch_only = [{"namespace": "espn_team_id", "value": "999"}]
    created = _create(
        admin_client, project, name="Branch team", identifiers=branch_only, headers=on_branch
    )
    assert created.status_code == 201, created.text
    labels = {row.id: row.project_branch_id for row in _live_entities(db_session, project)}
    assert labels[uuid.UUID(created.json()["id"])] == branch.id
    assert (
        _create(admin_client, project, identifiers=branch_only, headers=on_branch).json()["id"]
        == (created.json()["id"])
    )

    # A branch claim never makes a Main create return a branch-only entity.
    on_main = _create(admin_client, project, name="Main team", identifiers=branch_only)
    assert on_main.status_code == 201, on_main.text
    assert on_main.json()["id"] != created.json()["id"]
    main_entity = db_session.get(Entity, uuid.UUID(on_main.json()["id"]))
    assert main_entity is not None and main_entity.project_branch_id is None


def test_branch_resolves_a_copied_main_entity_to_its_working_copy(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    _seed_types(db_session, project)
    main_id = uuid.UUID(_create(admin_client, project).json()["id"])
    branch = create_project_branch(db_session, project=project, name="edit", actor_id=admin_user.id)
    db_session.commit()
    with selected_branch_scope(branch.id):
        main_entity = db_session.get(Entity, main_id)
        assert main_entity is not None
        working = ensure_branch_entity(db_session, main_entity)
        working_id = working.id
        db_session.commit()
    assert working_id != main_id

    response = _create(admin_client, project, headers={"X-Lodge-Branch-Id": str(branch.id)})
    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(working_id)
    assert _create(admin_client, project).json()["id"] == str(main_id)


def test_api_key_with_write_entities_creates_idempotently(
    client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_types(db_session, project)
    owner = User(
        id=uuid.uuid4(),
        email=f"loader-{uuid.uuid4().hex[:8]}@test.local",
        display_name="Loader",
        hashed_password="x",
        is_active=True,
        tenant_id=DEFAULT_TEST_TENANT_ID,
    )
    db_session.add(owner)
    db_session.flush()
    add_member(db_session, project_id=project.id, user_id=owner.id, role="editor")
    issued = issue_api_key(
        db_session,
        name="loader",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        project_ids=[project.id],
        scopes=["write:entities"],
    )
    db_session.commit()
    headers = {"Authorization": f"Bearer {issued.plaintext}"}

    first = _create(client, project, headers=headers)
    second = _create(client, project, headers=headers)
    assert (first.status_code, second.status_code) == (201, 200), (first.text, second.text)
    assert first.json()["id"] == second.json()["id"]
    assert (
        len(db_session.exec(select(Entity.id).where(col(Entity.project_id) == project.id)).all())
        == 1
    )


def test_matched_entity_is_returned_through_canonical_read_requirements(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from backend.tests.support.guest_access import define_dimension, restrict_entity
    from backend.tests.support.protected_values import protect_property

    _seed_types(db_session, project)
    created = _create(admin_client, project, properties={"salary": "100", "city": "Madison"})
    entity_id = uuid.UUID(created.json()["id"])
    keys = define_dimension(db_session, project, "identifiers", ["staff"])
    protect_property(db_session, keys, entity_id, "salary", "staff")
    db_session.commit()
    again = _create(admin_client, project)
    assert again.status_code == 200, again.text
    assert again.json()["properties"]["city"] == "Madison"
    assert "salary" not in again.json()["properties"]
    restrict_entity(db_session, keys, entity_id, "staff")
    db_session.commit()
    hidden = _create(admin_client, project)
    assert hidden.status_code == 409, hidden.text
    assert str(entity_id) not in hidden.text
