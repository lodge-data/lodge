"""A complete record transfer must never substitute redacted source content."""

import uuid

import pytest

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.knowledge.entities import EntityRelationship
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.access.test_data_access_operation_writes import _target
from backend.tests.contracts.access.test_redacted_echo_contract import (
    caller_headers as caller_headers,
)
from backend.tests.support.guest_access import define_dimension, owner_role, restrict_record
from backend.workers.library_transfers import run_library_transfer


# Library transfers refuse API keys before any record is read, so only a signed-in
# session reaches complete-record admission.
@pytest.mark.parametrize("caller_headers", ["session"], indirect=True)
@pytest.mark.parametrize("kind", ["entity", "relationship"])
@pytest.mark.parametrize("scope", ["object", "property"])
def test_complete_transfer_requires_every_canonical_record_and_property_grant(
    monkeypatch, client, db_session, project, normal_user, caller_headers, kind, scope
):
    first = _target(db_session, project)
    if kind == "entity":
        source = first
        table = "entities"
    else:
        second = _target(db_session, project, "Other endpoint")
        source = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=first.id,
            to_entity_id=second.id,
            relationship_type="associated_with",
            properties={"status": "Unabridged confidential fact"},
        )
        db_session.add(source)
        db_session.commit()
        table = "entity_relationships"

    identity = source.id
    defined = define_dimension(db_session, project, "transfer", ["allowed"])
    source_id, grant_id = uuid.uuid4(), uuid.uuid4()
    if scope == "object":
        restrict_record(db_session, defined, table, identity, "allowed")
    else:
        with owner_role(db_session):
            set_rule_properties(
                db_session,
                project.id,
                AssetKind(kind),
                identity,
                source_id,
                {
                    "status": AccessRequirements(
                        frozenset(
                            {
                                ScopeRequirement(
                                    defined.dimension, frozenset({defined.keys["allowed"]})
                                )
                            }
                        )
                    )
                },
            )
    db_session.commit()

    def set_grant(allowed):
        with owner_role(db_session):
            replace_principal_grants(
                db_session,
                project.id,
                AccessPrincipal("user", str(normal_user.id)),
                source_kind="direct",
                source_id=grant_id,
                key_ids=[defined.keys["allowed"]] if allowed else [],
            )
        db_session.commit()

    dispatched = []
    monkeypatch.setattr(
        run_library_transfer, "send_with_options", lambda **kw: dispatched.append(kw)
    )
    url = f"/api/projects/{project.id}/library/transfers"
    payload = {"operation": "download", "items": [{"type": kind, "id": str(identity)}]}

    set_grant(False)
    refused = client.post(url, json=payload, headers=caller_headers)
    assert refused.status_code == 404, refused.text
    assert "confidential" not in refused.text
    assert dispatched == []

    set_grant(True)
    allowed = client.post(url, json=payload, headers=caller_headers)
    assert allowed.status_code == 202, allowed.text
    assert allowed.json()["state"] == "queued"
    assert len(dispatched) == 1
    job = uuid.UUID(allowed.json()["id"])

    set_grant(False)
    revoked = client.post(url, json=payload, headers=caller_headers)
    assert revoked.status_code == 404, revoked.text
    assert len(dispatched) == 1
    cancelled = client.post(f"{url}/{job}/cancel", headers=caller_headers)
    assert cancelled.status_code == 200, cancelled.text
