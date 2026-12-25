"""Real HTTP writes must honor canonical operation requirements independently of reads."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.support.database_roles import owner_role


def _target(session, project, name="Editable record"):
    if not session.scalar(
        text("SELECT id FROM entity_type_definitions WHERE project_id=:p AND name='record'"),
        {"p": project.id},
    ):
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="record",
                display_name="Record",
                properties=[
                    {"name": field, "type": "string", "temporal": False}
                    for field in ("status", "note")
                ],
            )
        )
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="record",
        canonical_name=name,
        properties={"status": "Original", "note": "Original"},
    )
    session.add(row)
    session.commit()
    return row


def _restriction(session, project, target, properties=(), *, kind=AssetKind.ENTITY):
    with owner_role(session):
        dimension, key, source = (uuid.uuid4() for _ in range(3))
        session.execute(
            text(
                "INSERT INTO access_dimensions(id,tenant_id,project_id,kind,key,name) "
                "VALUES(:id,:t,:p,'marking',:name,'Write approval')"
            ),
            {"id": dimension, "t": project.tenant_id, "p": project.id, "name": str(dimension)},
        )
        session.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                "VALUES(:id,:t,:p,:d,'approved','Approved writer')"
            ),
            {"id": key, "t": project.tenant_id, "p": project.id, "d": dimension},
        )
        requirement = AccessRequirements(markings=frozenset({key}))
        set_rule_operations(
            session,
            project.id,
            kind,
            target.id,
            source,
            frozenset({"write"}),
            AccessRequirements() if properties else requirement,
            {name: requirement for name in properties},
        )
        session.commit()
    return key, source


def _clearance(session, project, user, key, source):
    with owner_role(session):
        replace_principal_grants(
            session,
            project.id,
            AccessPrincipal("user", str(user.id)),
            source_kind="direct",
            source_id=source,
            key_ids=[] if key is None else [key],
        )
        session.commit()


@pytest.mark.parametrize("on_branch", [False, True])
def test_write_only_requirement_allows_read_but_refuses_profile_mutation(
    admin_client, db_session, project, admin_user, on_branch
):
    target = _target(db_session, project)
    key, source = _restriction(db_session, project, target)
    headers = {}
    if on_branch:
        from backend.tests.api.branches.test_branch_entity_profile_writes import _branch

        headers["X-Lodge-Branch-Id"] = str(_branch(db_session, project).id)
    read = admin_client.get(f"/api/ontology/entities/{target.id}", headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["canonical_name"] == "Editable record"
    refused = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"display_name": "Forbidden edit"},
        headers=headers,
    )
    assert refused.status_code == 404, refused.text
    db_session.expire_all()
    assert db_session.get(Entity, target.id).canonical_name == "Editable record"
    _clearance(db_session, project, admin_user, key, source)
    allowed = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"display_name": "Approved edit"},
        headers=headers,
    )
    assert allowed.status_code == 200, allowed.text
    _clearance(db_session, project, admin_user, None, source)
    revoked = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"display_name": "Revoked edit"},
        headers=headers,
    )
    assert revoked.status_code == 404, revoked.text


def test_field_write_requirement_refuses_only_requested_properties(
    admin_client, db_session, project, admin_user
):
    target = _target(db_session, project)
    key, source = _restriction(db_session, project, target, ("status",))
    refused = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"status": "Forbidden"}, "corrects": ["status"]},
    )
    assert refused.status_code == 403, refused.text
    unrelated = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"note": "Allowed"}, "corrects": ["note"]},
    )
    assert unrelated.status_code == 200, unrelated.text
    db_session.expire_all()
    current = db_session.get(Entity, target.id)
    assert current.properties["status"] == "Original"
    assert current.properties["note"] == "Allowed"
    _clearance(db_session, project, admin_user, key, source)
    allowed = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"status": "Approved"}, "corrects": ["status"]},
    )
    assert allowed.status_code == 200, allowed.text


def test_batch_profile_mutation_applies_the_same_operation_gate_per_record(
    admin_client, db_session, project
):
    protected = _target(db_session, project, "Protected")
    other = _target(db_session, project, "Other")
    _restriction(db_session, project, protected)
    response = admin_client.post(
        "/api/ontology/entities/profiles/batch",
        json={
            "items": [
                {"entity_id": str(protected.id), "display_name": "Forbidden"},
                {"entity_id": str(other.id), "display_name": "Allowed"},
            ]
        },
    )
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [(row["ok"], row["status"]) for row in results] == [(False, 404), (True, 200)]
    db_session.expire_all()
    assert db_session.get(Entity, protected.id).canonical_name == "Protected"
    assert db_session.get(Entity, other.id).canonical_name == "Allowed"


@pytest.mark.parametrize("action", ["insert", "change", "delete"])
def test_dated_property_writes_use_the_selected_field_operation_requirement(
    admin_client, db_session, project, admin_user, action
):
    target = _target(db_session, project)
    observation = EntityTimeSeriesObservation(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_id=target.id,
        property_name="status",
        observed_at=datetime(2022, 1, 1, tzinfo=timezone.utc),
        valid_from=datetime(2020, 1, 1, tzinfo=timezone.utc),
        value="Original",
        value_type="string",
        deduplication_key=uuid.uuid4().hex,
        evidence="Original recorded evidence",
        actor_id=admin_user.id,
    )
    db_session.add(observation)
    db_session.commit()
    key, source = _restriction(db_session, project, target, ("status",))

    def request():
        if action == "delete":
            return admin_client.delete(
                f"/api/ontology/entities/{target.id}/timeseries/status/observations/{observation.id}",
                params={"project_id": str(project.id)},
            )
        if action == "change":
            return admin_client.post(
                f"/api/ontology/entities/{target.id}/properties/status/changes",
                json={
                    "project_id": str(project.id),
                    "value": "Changed",
                    "changed_on": "2023-01-01T00:00:00Z",
                    "previous_since": "2020-01-01T00:00:00Z",
                    "evidence": "Recorded change",
                },
            )
        return admin_client.post(
            f"/api/ontology/entities/{target.id}/timeseries/status/observations",
            json={
                "project_id": str(project.id),
                "observations": [
                    {
                        "observed_at": "2024-01-01T00:00:00Z",
                        "valid_from": "2023-01-01T00:00:00Z",
                        "value": "New",
                        "value_type": "string",
                        "evidence": "Recorded source",
                    }
                ],
            },
        )

    refused = request()
    assert refused.status_code == (403 if action == "change" else 404), refused.text
    db_session.expire_all()
    assert db_session.get(EntityTimeSeriesObservation, observation.id) is not None
    assert (
        db_session.scalar(
            text("SELECT count(*) FROM entity_timeseries_observations WHERE entity_id=:id"),
            {"id": target.id},
        )
        == 1
    )
    _clearance(db_session, project, admin_user, key, source)
    accepted = request()
    assert accepted.status_code == (204 if action == "delete" else 201), accepted.text


def test_canonical_read_protection_also_refuses_selected_field_writes(
    admin_client, db_session, project, admin_user
):
    target = _target(db_session, project)
    key, source = _restriction(db_session, project, target, ("status",))
    with owner_role(db_session):
        set_rule_operations(
            db_session,
            project.id,
            AssetKind.ENTITY,
            target.id,
            source,
            frozenset(),
            AccessRequirements(),
            {},
        )
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            target.id,
            source,
            {"status": AccessRequirements(markings=frozenset({key}))},
        )
        db_session.commit()
    refused = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"status": "Forbidden overwrite"}, "corrects": ["status"]},
    )
    assert refused.status_code == 403, refused.text
    unrelated = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"note": "Allowed"}, "corrects": ["note"]},
    )
    assert unrelated.status_code == 200, unrelated.text
    _clearance(db_session, project, admin_user, key, source)
    allowed = admin_client.patch(
        f"/api/ontology/entities/{target.id}/profile",
        json={"properties": {"status": "Approved"}, "corrects": ["status"]},
    )
    assert allowed.status_code == 200, allowed.text


def test_deleting_a_relationship_requires_write_access_to_its_complete_properties(
    admin_client, db_session, project, admin_user
):
    first = _target(db_session, project, "First endpoint")
    second = _target(db_session, project, "Second endpoint")
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=first.id,
        to_entity_id=second.id,
        relationship_type="connected",
        properties={"status": "Original"},
    )
    db_session.add(relationship)
    db_session.commit()
    key, source = _restriction(
        db_session, project, relationship, ("status",), kind=AssetKind.RELATIONSHIP
    )
    url = f"/api/ontology/relationships/{relationship.id}"
    refused = admin_client.delete(url, params={"project_id": str(project.id)})
    assert refused.status_code == 404, refused.text
    db_session.expire_all()
    assert db_session.get(EntityRelationship, relationship.id) is not None
    _clearance(db_session, project, admin_user, key, source)
    allowed = admin_client.delete(url, params={"project_id": str(project.id)})
    assert allowed.status_code == 204, allowed.text
