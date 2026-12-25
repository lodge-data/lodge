"""Changed identity evidence cannot silently weaken a live classification."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution_identity import (
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.project_branches import ProjectBranch
from backend.models.tenants.tenants import Tenant
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.identifier_facts import with_identifier_facts
from backend.modules.permissions.data_access.rule_store import (
    RuleError,
    create_rule,
    definition_of,
    validate_rule,
)
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.integration.access.test_access_rules_engine import (
    _actor,
    _authorized_input,
    _review_rule_inputs,
    _run,
    _visible,
)
from backend.tests.integration.branches.test_branch_data_access_inheritance import _copy
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.fixture
def identity_input(owner_engine, access_fixture):
    f = access_fixture
    namespace = IdentityNamespace(tenant_id=f.tenant, name="employee_id", display_name="Employee")
    entity = Entity(
        project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Person"
    )
    with Session(owner_engine) as session:
        session.add_all([namespace, entity])
        session.flush()
        claim = EntityIdentifierClaim(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_id=entity.id,
            entity_type_name="person",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="first",
            normalized_value="first",
            validation_status="valid",
        )
        session.add(claim)
        session.flush()
        entity_id, namespace_id, claim_id = entity.id, namespace.id, claim.id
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
        stored = create_rule(
            session, f.project, _actor(f), name="Verified employee identity", rule=rule
        )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=stored.id,
            key_ids=[f.first],
        )
        _review_rule_inputs(session, f, stored.id)
        session.commit()
    _run(owner_engine)
    try:
        yield f, entity_id, namespace_id, claim_id, stored
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM access_rules WHERE id=:id"), {"id": stored.id})
            connection.execute(
                text("DELETE FROM entity_identifier_claims WHERE entity_id=:id"), {"id": entity_id}
            )
            connection.execute(
                text("DELETE FROM identity_namespaces WHERE id=:id"), {"id": namespace_id}
            )


def test_a_rule_reads_shared_and_own_namespaces_but_not_another_organizations(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        other = Tenant(name="Other organization", slug=f"other-{uuid.uuid4().hex[:8]}")
        session.add(other)
        session.flush()

        def validate(tenant_id):
            namespace = IdentityNamespace(
                tenant_id=tenant_id, name=f"badge_{uuid.uuid4().hex[:8]}", display_name="Badge"
            )
            session.add(namespace)
            session.flush()
            scope = {
                "dimension_id": f.dimension,
                "match": "all",
                "values": {"source": "identifier", "namespace_id": namespace.id},
            }
            validate_rule(
                session,
                f.project,
                ClassificationRule.model_validate(
                    {"selector": {"asset_kinds": ["entity"]}, "scopes": [scope]}
                ),
            )

        validate(None)
        validate(f.tenant)
        with pytest.raises(RuleError, match="identity namespace"):
            validate(other.id)
        session.rollback()


def test_identifier_value_and_revocation_need_current_authority(
    engine, owner_engine, identity_input
):
    f, entity, namespace, claim, stored = identity_input
    assert _visible(engine, f) == {"Person"}
    for sql in (
        "UPDATE entity_identifier_claims SET normalized_value='second' WHERE id=:id",
        "UPDATE entity_identifier_claims SET revoked_at=now() WHERE id=:id",
        "DELETE FROM entity_identifier_claims WHERE id=:id",
    ):
        with Session(owner_engine) as session:
            with pytest.raises(DBAPIError, match="Changing access identity evidence"):
                session.execute(text(sql), {"id": claim})
    with Session(owner_engine) as session:
        with _authorized_input(session, f, "entity", entity):
            session.execute(
                text("UPDATE entity_identifier_claims SET normalized_value='second' WHERE id=:id"),
                {"id": claim},
            )
        session.commit()
    assert _visible(engine, f) == set(), (
        "new identity evidence must close the record before refresh"
    )
    _run(owner_engine)
    assert _visible(engine, f) == set(), (
        "old identity key must not read the newly classified record"
    )
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=stored.id,
            key_ids=[f.second],
        )
        session.commit()
    assert _visible(engine, f) == {"Person"}


def test_duplicate_and_provenance_only_changes_do_not_require_new_authority(
    engine, owner_engine, identity_input
):
    f, entity, namespace, claim, stored = identity_input
    with Session(owner_engine) as session:
        original = session.get(EntityIdentifierClaim, claim)
        duplicate = EntityIdentifierClaim(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_id=entity,
            entity_type_name="person",
            namespace_id=namespace,
            namespace_name="employee_id",
            raw_value="FIRST",
            normalized_value="first",
            validation_status="valid",
        )
        session.add(duplicate)
        session.flush()
        duplicate_id = duplicate.id
        original.confidence = 0.5
        session.add(original)
        session.commit()
    assert _visible(engine, f) == {"Person"}
    with Session(owner_engine) as session:
        session.execute(
            text("DELETE FROM entity_identifier_claims WHERE id=:id"), {"id": duplicate_id}
        )
        session.commit()
    assert _visible(engine, f) == {"Person"}


def test_attestation_facts_are_complete_and_match_the_classifier(owner_engine, identity_input):
    f, entity, namespace, claim, stored = identity_input
    with Session(owner_engine) as session:
        facts = session.scalar(
            text("SELECT lodge_private.identifier_input_facts(:p,:e,CAST(:rule AS jsonb))"),
            {"p": f.project, "e": entity, "rule": json.dumps(definition_of(stored.rule))},
        )
        assert facts == {str(namespace): ["first"]}
        assert (
            session.scalar(
                text("SELECT lodge_private.identifier_input_facts(:p,:e,CAST(:rule AS jsonb))"),
                {"p": uuid.uuid4(), "e": entity, "rule": json.dumps(definition_of(stored.rule))},
            )
            == {}
        )


def test_branch_only_claim_on_inherited_root_requires_authority_and_holds_immediately(
    engine, owner_engine, identity_input
):
    f, entity, namespace, claim, stored = identity_input
    with Session(owner_engine) as session:
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Inherited identity")
        session.add(branch)
        session.commit()
        branch_id = branch.id
    assert _visible(engine, f) == {"Person"}, "An empty branch does not stale an exact approval"

    def new_claim():
        return EntityIdentifierClaim(
            project_id=f.project,
            tenant_id=f.tenant,
            project_branch_id=branch_id,
            entity_id=entity,
            entity_type_name="person",
            namespace_id=namespace,
            namespace_name="employee_id",
            raw_value="second",
            normalized_value="second",
            validation_status="valid",
        )

    with Session(owner_engine) as session, selected_branch_scope(branch_id):
        session.add(new_claim())
        with pytest.raises(DBAPIError, match="Changing access identity evidence"):
            session.flush()
    with Session(owner_engine) as session, selected_branch_scope(branch_id):
        with _authorized_input(session, f, "entity", entity):
            session.add(new_claim())
            session.flush()
        session.commit()
    assert _visible(engine, f) == set(), "Main must close before the branch identity refresh"
    _run(owner_engine)
    assert _visible(engine, f) == set(), "The inherited branch adds its second required identity"
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=stored.id,
            key_ids=[f.first, f.second],
        )
        session.commit()
    assert _visible(engine, f) == {"Person"}


@pytest.fixture(params=["logical", "physical"])
def branch_identity(engine, owner_engine, access_fixture, request):
    f = access_fixture
    ids = _copy(engine, owner_engine, f, classified=False)
    with Session(owner_engine) as session:
        namespace = IdentityNamespace(
            tenant_id=f.tenant, name="branch_employee", display_name="Employee"
        )
        sibling = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Sibling")
        session.add_all([namespace, sibling])
        session.flush()
        namespace_id, sibling_id = namespace.id, sibling.id
        target = ids.source if request.param == "logical" else ids.working
        claims = []
        for branch, entity, value in (
            (None, ids.source, "first"),
            (ids.branch, target, "second"),
            (sibling_id, ids.source, "sibling"),
        ):
            with selected_branch_scope(branch):
                claim = EntityIdentifierClaim(
                    project_id=f.project,
                    tenant_id=f.tenant,
                    project_branch_id=branch,
                    entity_id=entity,
                    entity_type_name="record",
                    namespace_id=namespace_id,
                    namespace_name="branch_employee",
                    raw_value=value,
                    normalized_value=value,
                    validation_status="valid",
                )
                session.add(claim)
                session.flush()
                claims.append(claim.id)
        rule = ClassificationRule.model_validate(
            {
                "selector": {"asset_kinds": ["entity"]},
                "scopes": [
                    {
                        "dimension_id": f.dimension,
                        "match": "all",
                        "values": {
                            "source": "identifier",
                            "namespace_id": namespace_id,
                        },
                    }
                ],
            }
        )
        stored = create_rule(session, f.project, _actor(f), name="Branch identity", rule=rule)
        _review_rule_inputs(session, f, stored.id)
        session.commit()
    _run(owner_engine)
    try:
        yield f, ids, namespace_id, claims, target, stored
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM access_rules WHERE id=:id"), {"id": stored.id})
            connection.execute(
                text("DELETE FROM entity_identifier_claims WHERE id=ANY(:ids)"), {"ids": claims}
            )
            connection.execute(
                text("DELETE FROM identity_namespaces WHERE id=:id"), {"id": namespace_id}
            )


def test_branch_identifier_facts_and_review_share_exact_inherited_claims(
    owner_engine, branch_identity
):
    f, ids, namespace, claims, target, stored = branch_identity
    with Session(owner_engine) as session:
        records = [{"id": str(value)} for value in (ids.source, ids.working)]
        loaded = with_identifier_facts(session, f.project, AssetKind.ENTITY, records, [stored.rule])
        assert [record["_access_identifiers"] for record in loaded] == [
            {str(namespace): ["first"]},
            {str(namespace): ["first", "second"]},
        ]
        for record in loaded:
            facts = session.scalar(
                text("SELECT lodge_private.identifier_input_facts(:p,:e,CAST(:rule AS jsonb))"),
                {
                    "p": f.project,
                    "e": uuid.UUID(record["id"]),
                    "rule": json.dumps(definition_of(stored.rule)),
                },
            )
            assert facts == record["_access_identifiers"]


def test_branch_claim_changes_require_authority_and_main_changes_refresh_every_copy(
    engine,
    owner_engine,
    branch_identity,
):
    f, ids, namespace, claims, target, stored = branch_identity

    def grant(*keys):
        with Session(owner_engine) as session:
            replace_principal_grants(
                session,
                f.project,
                f.principal,
                source_kind="direct",
                source_id=stored.id,
                key_ids=keys,
            )
            session.commit()

    with Session(owner_engine) as session:
        sibling = session.scalar(
            text("SELECT id FROM access_keys WHERE dimension_id=:dimension AND value='sibling'"),
            {"dimension": f.dimension},
        )
        assert sibling is not None, "An inherited root retains each distinct branch identity floor"
    grant(f.first, sibling)
    assert _visible(engine, f) == set(), "Main evidence cannot bypass the branch's second identity"
    grant(f.first, f.second, sibling)
    assert _visible(engine, f) == {"Access source"}
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError, match="Changing access identity evidence"):
            session.execute(
                text("DELETE FROM entity_identifier_claims WHERE id=:id"), {"id": claims[1]}
            )
    with Session(owner_engine) as session:
        with _authorized_input(session, f, "entity", ids.source):
            session.execute(
                text("UPDATE entity_identifier_claims SET normalized_value='second' WHERE id=:id"),
                {"id": claims[0]},
            )
        session.commit()
    assert _visible(engine, f) == set(), (
        "A Main claim change must hold all affected physical copies"
    )
    _run(owner_engine)
    grant(f.second, sibling)
    assert _visible(engine, f) == {"Access source"}, (
        "Both Main and its branch must release their reviewed holds"
    )
    with Session(owner_engine) as session:
        with _authorized_input(session, f, "entity", target):
            session.execute(
                text("DELETE FROM entity_identifier_claims WHERE id=:id"), {"id": claims[1]}
            )
        session.commit()
    _run(owner_engine)
    assert _visible(engine, f) == {"Access source"}
