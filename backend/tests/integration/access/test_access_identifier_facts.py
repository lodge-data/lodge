"""Identity-derived classifications consume only valid in-project evidence."""

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution_identity import (
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.identifier_facts import with_identifier_facts
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.tests.support.data_access import access_fixture as access_fixture


def test_identifier_evidence_excludes_revoked_invalid_and_foreign_tenant_claims(
    owner_engine, access_fixture
):
    f = access_fixture
    namespace = IdentityNamespace(name="employee_id", display_name="Employee", tenant_id=f.tenant)
    entity = Entity(
        project_id=f.project, tenant_id=f.tenant, entity_type="Person", canonical_name="Person"
    )
    claims = []
    try:
        with Session(owner_engine) as session:
            session.add(namespace)
            session.add(entity)
            session.flush()
            for value in ("valid", "revoked", "unvalidated"):
                claim = EntityIdentifierClaim(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    entity_id=entity.id,
                    entity_type_name="Person",
                    namespace_id=namespace.id,
                    namespace_name=namespace.name,
                    raw_value=value,
                    normalized_value=value,
                    validation_status="unvalidated" if value == "unvalidated" else "valid",
                    revoked_at=datetime.now(timezone.utc) if value == "revoked" else None,
                )
                session.add(claim)
                claims.append(claim.id)
            session.commit()
            entity_id, namespace_id = entity.id, namespace.id
        with (
            pytest.raises(IntegrityError, match="another tenant"),
            owner_engine.begin() as connection,
        ):
            connection.execute(
                text("UPDATE entity_identifier_claims SET tenant_id=:t WHERE id=:id"),
                {"t": uuid.uuid4(), "id": claims[0]},
            )
        rule = ClassificationRule.model_validate(
            {
                "selector": {"asset_kinds": ["entity"]},
                "scopes": [
                    {
                        "dimension_id": f.dimension,
                        "match": "all",
                        "values": {"source": "identifier", "namespace_id": namespace_id},
                    }
                ],
            }
        )
        # User-shaped metadata cannot substitute its own verified facts.
        records = [{"id": str(entity_id), "_access_identifiers": {str(namespace_id): ["forged"]}}]
        with Session(owner_engine) as session:
            loaded = with_identifier_facts(session, f.project, AssetKind.ENTITY, records, [rule])
            assert loaded[0]["_access_identifiers"] == {str(namespace_id): ["valid"]}
            assert records[0]["_access_identifiers"][str(namespace_id)] == ["forged"]
            foreign = with_identifier_facts(
                session, uuid.uuid4(), AssetKind.ENTITY, records, [rule]
            )
            assert foreign[0]["_access_identifiers"] == {}
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM entity_identifier_claims WHERE id=ANY(:ids)"), {"ids": claims}
            )
            connection.execute(
                text("DELETE FROM identity_namespaces WHERE id=:id"), {"id": namespace.id}
            )
