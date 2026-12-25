"""An approval binds every selected input restriction, revision, and live authority."""

import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.aggregate_authority import (
    approve_benchmark_from_evidence,
    authorize_benchmark_approval,
    authorize_benchmark_execution,
    benchmark_selection_fingerprint,
)
from backend.modules.permissions.data_access.aggregate_rules import AggregateReleaseDefinition
from backend.modules.permissions.data_access.aggregate_store import (
    disclosure_policy,
    save_benchmark,
)
from backend.modules.permissions.data_access.authority import Actor, AuthorityRequired
from backend.modules.permissions.data_access.rule_store import RuleConflict, RuleError
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture


def _saved(session, f):
    session.execute(
        text("UPDATE users SET is_admin=true WHERE id=:u"), {"u": f.principal.principal_id}
    )
    source = Entity(
        project_id=f.project,
        tenant_id=f.tenant,
        entity_type="athlete",
        canonical_name="Benchmark source",
        properties={"person": "p1", "score": 20},
    )
    session.add(source)
    session.flush()
    definition = AggregateReleaseDefinition.model_validate(
        {
            "sources": [
                {"kind": "entity", "id": str(source.id), "properties": ["person", "score"]}
            ],
            "metric": {"operation": "avg", "property": "score"},
            "protectedunit": {"property": "person"},
            "cohort": {"unit_ids": ["p1", "p2"]},
            "resultaudience": {},
            "privacy": {
                "value_bounds": [0, 100],
                "disclosurepolicy": str(disclosure_policy(session, f.project)),
            },
        }
    )
    rule = save_benchmark(
        session,
        f.project,
        Actor(uuid.UUID(f.principal.principal_id), administrator=True),
        name="Average",
        definition=definition,
    )
    return rule["id"], definition


def _evidence(definition, tuples=(), revision="a" * 64):
    return [
        {
            "kind": source.kind.value,
            "id": str(source.id),
            "source_revision": revision,
            "selection_fingerprint": benchmark_selection_fingerprint(definition),
            "tuple_ids": [str(item) for item in tuples],
        }
        for source in definition.sources
    ]


def test_approval_captures_row_restrictions_and_rejects_revision_or_tuple_expansion(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        rule, definition = _saved(session, f)
        first = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.first}))})),
        )
        second = intern_requirements(
            session,
            f.project,
            AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({f.second}))})),
        )
        authorize_benchmark_approval(
            session, f.project, rule, 1, uuid.UUID(f.principal.principal_id)
        )
        with pytest.raises(RuleError, match="each approved source"):
            approve_benchmark_from_evidence(
                session, f.project, rule, 1, uuid.UUID(f.principal.principal_id), source_evidence=[]
            )
        result = approve_benchmark_from_evidence(
            session,
            f.project,
            rule,
            1,
            uuid.UUID(f.principal.principal_id),
            source_evidence=_evidence(definition, [first]),
        )
        assert str(first) in {
            requirement["tuple_id"]
            for source in result.source_snapshot
            for requirement in source["requirements"]
        }
        authorize_benchmark_execution(
            session, f.project, rule, 1, source_evidence=_evidence(definition, [first])
        )
        with pytest.raises(RuleConflict, match="Source data or access changed"):
            authorize_benchmark_execution(
                session, f.project, rule, 1, source_evidence=_evidence(definition, [second])
            )
        with pytest.raises(RuleConflict, match="Source data or access changed"):
            authorize_benchmark_execution(
                session,
                f.project,
                rule,
                1,
                source_evidence=_evidence(definition, [first], "b" * 64),
            )
        session.rollback()


def test_approval_requires_input_removal_authority_and_active_approver(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        rule, definition = _saved(session, f)
        restricted = intern_requirements(
            session, f.project, AccessRequirements(markings=frozenset({f.marking}))
        )
        with pytest.raises(AuthorityRequired):
            approve_benchmark_from_evidence(
                session,
                f.project,
                rule,
                1,
                uuid.UUID(f.principal.principal_id),
                source_evidence=_evidence(definition, [restricted]),
            )
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,dimension_id,key_id,"
                "holder_kind,holder_id,may_remove) SELECT :t,:p,dimension_id,id,'user',:u,true "
                "FROM access_keys WHERE id=:key"
            ),
            {"t": f.tenant, "p": f.project, "u": f.principal.principal_id, "key": f.marking},
        )
        approve_benchmark_from_evidence(
            session,
            f.project,
            rule,
            1,
            uuid.UUID(f.principal.principal_id),
            source_evidence=_evidence(definition, [restricted]),
        )
        session.execute(
            text("UPDATE users SET is_active=false WHERE id=:u"), {"u": f.principal.principal_id}
        )
        with pytest.raises(PermissionError, match="no longer active"):
            authorize_benchmark_execution(session, f.project, rule, 1)
        session.rollback()


def test_ordinary_request_connection_cannot_approve_unseen_data(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        rule, definition = _saved(session, f)
        session.commit()
    with Session(engine) as session:
        with pytest.raises(PermissionError, match="trusted worker"):
            approve_benchmark_from_evidence(
                session,
                f.project,
                rule,
                1,
                uuid.UUID(f.principal.principal_id),
                source_evidence=_evidence(definition),
            )


def test_identity_alias_cannot_reset_project_disclosure_history():
    from backend.modules.permissions.data_access.aggregate_rules import ProtectedUnit

    assert ProtectedUnit(property="person").namespace == "project"
    with pytest.raises(ValidationError):
        ProtectedUnit(property="person", namespace="fresh-private-history")


def test_benchmark_receipt_cannot_forge_an_approval(engine, owner_engine, access_fixture):
    from sqlalchemy.exc import DBAPIError

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.permissions.data_access.admin_writes import authorize_admin_transaction

    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        rule, definition = _saved(session, f)
        session.commit()
    forged = {"actor": actor, "rule": rule, "p": f.project, "def": definition.model_dump_json()}
    for statement in (
        "UPDATE access_aggregate_rule_versions SET approved_by=:actor,approved_at=now() "
        "WHERE rule_id=:rule AND version=1",
        "UPDATE access_aggregate_rule_versions SET source_snapshot='[{}]'::jsonb "
        "WHERE rule_id=:rule AND version=1",
        "INSERT INTO access_aggregate_rule_versions(tenant_id,project_id,rule_id,version,"
        "definition,created_by,approved_by,approved_at) SELECT tenant_id,id,:rule,2,"
        "CAST(:def AS jsonb),:actor,:actor,now() FROM projects WHERE id=:p",
    ):
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            Session(engine) as session,
        ):
            authorize_admin_transaction(
                session, f.project, actor, operation="aggregates", targets=[str(rule)]
            )
            with pytest.raises(DBAPIError, match="approval worker") as error:
                session.execute(text(statement), forged)
            assert error.value.orig.pgcode == "42501"
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        # The same receipt still lets the request create an unapproved version.
        authorize_admin_transaction(
            session, f.project, actor, operation="aggregates", targets=[str(rule)]
        )
        session.execute(
            text(
                "INSERT INTO access_aggregate_rule_versions(tenant_id,project_id,rule_id,version,"
                "definition,created_by) SELECT tenant_id,id,:rule,2,CAST(:def AS jsonb),:actor "
                "FROM projects WHERE id=:p"
            ),
            forged,
        )
        session.rollback()
    with Session(owner_engine) as session:
        assert session.execute(
            text(
                "SELECT approved_by,approved_at,source_snapshot "
                "FROM access_aggregate_rule_versions WHERE rule_id=:rule"
            ),
            {"rule": rule},
        ).all() == [(None, None, [])]
