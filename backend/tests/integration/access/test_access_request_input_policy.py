"""Ordinary request writes use a narrow authority probe without metadata access."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

import backend.core.db.input_writes  # noqa: F401
from backend.core.middleware.principal_context import (
    request_principal_scope,
    set_request_principal,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.input_policy import allowed_input_purposes
from backend.tests.integration.access.test_access_grant_input_guard import _setup
from backend.tests.integration.access.test_access_identifier_input_guard import (
    identity_input as identity_input,
)
from backend.tests.support.data_access import access_fixture as access_fixture


def _authority(engine, f, enabled):
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM access_key_authorities WHERE project_id=:p"), {"p": f.project}
        )
        if enabled:
            connection.execute(
                text(
                    "INSERT INTO access_key_authorities(tenant_id,project_id,"
                    "dimension_id,holder_kind,holder_id,may_grant) VALUES (:t,:p,:d,"
                    "'user',:u,true)"
                ),
                {"t": f.tenant, "p": f.project, "d": f.dimension, "u": f.principal.principal_id},
            )


def _person(engine, f):
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET tenant_id=:t,is_admin=false WHERE id=:u"),
            {"t": f.tenant, "u": f.principal.principal_id},
        )


def test_request_orm_proof_does_not_admit_governance_reads(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        target = _setup(session, f)
    _person(owner_engine, f)
    _authority(owner_engine, f, True)
    with request_principal_scope(), tenant_scope(f.tenant), Session(engine) as session:
        set_request_principal("user", f.principal.principal_id)
        assert "grant_inputs" in allowed_input_purposes(session, f.project, "entity")
        entity = session.get(Entity, target)
        assert entity is not None
        entity.properties = {**entity.properties, "team_id": "authorized"}
        session.add(entity)
        session.flush()
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_rules WHERE project_id=:p"), {"p": f.project}
            )
            == 0
        )
        assert session.scalar(text("SELECT count(*) FROM principal_verified_claims")) == 0
        assert not session.scalar(
            text("SELECT lodge_access_admin_write_allowed(:p,'read',:target)"),
            {"p": f.project, "target": str(f.project)},
        )
        session.commit()
    _authority(owner_engine, f, False)
    with request_principal_scope(), tenant_scope(f.tenant), Session(engine) as session:
        set_request_principal("user", f.principal.principal_id)
        entity = session.get(Entity, target)
        assert entity is not None
        entity.canonical_name = "Unrelated public edit"
        session.add(entity)
        session.commit()
        with pytest.raises(DBAPIError) as error:
            entity.properties = {**entity.properties, "team_id": "unauthorized"}
            session.add(entity)
            session.flush()
        assert error.value.orig.pgcode == "42501"
        session.rollback()


def test_missing_or_stale_input_policy_withholds_proof(owner_engine, access_fixture):
    from backend.core.middleware.principal_context import principal_scope

    f = access_fixture
    with Session(owner_engine) as session:
        _setup(session, f)
    _person(owner_engine, f)
    _authority(owner_engine, f, True)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(owner_engine) as session:
        assert "grant_inputs" in allowed_input_purposes(session, f.project, "entity")
        session.execute(
            text(
                "UPDATE lodge_private.access_input_policies SET "
                "definition_digest='stale' WHERE rule_id IN (SELECT id FROM "
                "access_rules WHERE project_id=:p)"
            ),
            {"p": f.project},
        )
        assert "grant_inputs" not in allowed_input_purposes(session, f.project, "entity")
        session.execute(
            text(
                "DELETE FROM lodge_private.access_input_policies WHERE rule_id "
                "IN (SELECT id FROM access_rules WHERE project_id=:p)"
            ),
            {"p": f.project},
        )
        assert "grant_inputs" not in allowed_input_purposes(session, f.project, "entity")


def test_profile_alias_writeback_uses_the_actual_initiator(engine, owner_engine, access_fixture):
    from backend.core.middleware.principal_context import principal_scope
    from backend.models.knowledge.entity_profiles import EntityProfile
    from backend.modules.ontology.entity_profiles.native_bulk import materialize_profiles_set_based
    from backend.modules.permissions.data_access.authority import Actor
    from backend.modules.permissions.data_access.rule_store import create_rule
    from backend.modules.permissions.data_access.rules import (
        FieldValues,
        GrantRule,
        GrantScope,
        PrincipalSelector,
        RelatedValues,
        RelationshipStep,
    )

    f = access_fixture
    with Session(owner_engine) as session:
        entity = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Person",
            aliases=["original"],
        )
        session.add(entity)
        session.flush()
        target = entity.id
        session.add(
            EntityProfile(
                entity_id=target,
                project_id=f.project,
                tenant_id=f.tenant,
                display_name="Person",
                source_fingerprint="old",
                user_overrides={"aliases": ["curated"]},
            )
        )
        session.flush()
        create_rule(
            session,
            f.project,
            Actor(uuid.UUID(f.principal.principal_id), administrator=True),
            name="Alias inputs",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(
                                RelationshipStep(
                                    relationship_type="member_of", direction="outgoing"
                                ),
                            ),
                            value=FieldValues(path=("aliases",)),
                        ),
                    ),
                ),
            ),
        )
        session.commit()
    actor_id = uuid.UUID(f.principal.principal_id)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            materialize_profiles_set_based(session, [target], actor_id=actor_id)
        assert error.value.orig.pgcode == "42501"
        _authority(owner_engine, f, True)
        materialize_profiles_set_based(session, [target], actor_id=actor_id)
        assert session.scalar(
            text("SELECT aliases FROM entities WHERE id=:id"), {"id": target}
        ) == ["curated"]


def test_bulk_orm_request_uses_exact_protected_input_receipts(engine, owner_engine, access_fixture):
    from sqlalchemy import update

    f = access_fixture
    with Session(owner_engine) as session:
        target = _setup(session, f)
    _authority(owner_engine, f, True)
    with request_principal_scope(), tenant_scope(f.tenant), Session(engine) as session:
        set_request_principal("user", f.principal.principal_id)
        session.execute(
            update(Entity).where(Entity.id == target).values(properties={"team_id": "bulk"})
        )
        assert (
            session.scalar(
                text("SELECT properties::jsonb->>'team_id' FROM entities WHERE id=:id"),
                {"id": target},
            )
            == "bulk"
        )
        assert not session.scalar(
            text("SELECT lodge_access_admin_write_allowed(:p,'read',:target)"),
            {"p": f.project, "target": str(f.project)},
        )


def test_request_identifier_edit_is_bound_to_the_parent_entity(engine, identity_input):
    from backend.models.knowledge.identity_resolution_identity import EntityIdentifierClaim

    f, entity_id, _, claim_id, _ = identity_input
    with request_principal_scope(), tenant_scope(f.tenant), Session(engine) as session:
        set_request_principal("user", f.principal.principal_id)
        claim = session.get(EntityIdentifierClaim, claim_id)
        assert claim is not None
        claim.normalized_value = "second"
        claim.raw_value = "second"
        session.add(claim)
        session.flush()
        assert session.scalar(
            text("SELECT lodge_access_admin_write_allowed(:p,'classification_inputs',:target)"),
            {"p": f.project, "target": f"entity:{entity_id}"},
        )


def test_lineage_service_insert_and_bulk_delete_use_request_input_proofs(
    engine, owner_engine, access_fixture
):
    from backend.modules.assets.types import AssetKind
    from backend.modules.lineage.service.edges import delete_edges, record_edge
    from backend.modules.permissions.data_access.authority import Actor
    from backend.modules.permissions.data_access.rule_store import create_rule
    from backend.modules.permissions.data_access.rules import (
        FieldValues,
        GrantRule,
        GrantScope,
        PrincipalSelector,
        RelatedValues,
        RelationshipStep,
    )

    f = access_fixture
    with Session(owner_engine) as session:
        first = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="First"
        )
        second = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="person",
            canonical_name="Second",
            properties={"team": "first"},
        )
        session.add_all([first, second])
        session.flush()
        first_id, second_id = first.id, second.id
        create_rule(
            session,
            f.project,
            Actor(uuid.UUID(f.principal.principal_id), administrator=True),
            name="Lineage grant",
            rule=GrantRule(
                selector=PrincipalSelector(source="linked_entity"),
                scopes=(
                    GrantScope(
                        dimension_id=f.dimension,
                        values=RelatedValues(
                            path=(
                                RelationshipStep(
                                    domain="lineage",
                                    relationship_type="derived_from",
                                    direction="outgoing",
                                ),
                            ),
                            value=FieldValues(path=("properties", "team")),
                        ),
                    ),
                ),
            ),
        )
        session.commit()
    _authority(owner_engine, f, True)
    with request_principal_scope(), tenant_scope(f.tenant), Session(engine) as session:
        set_request_principal("user", f.principal.principal_id)
        edge = record_edge(
            session,
            upstream_kind=AssetKind.ENTITY,
            upstream_id=first_id,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=second_id,
            edge_type="derived_from",
            created_by=uuid.UUID(f.principal.principal_id),
            tenant_id=f.tenant,
        )
        assert edge.id is not None
        assert delete_edges(session, [edge.id]) == 1
