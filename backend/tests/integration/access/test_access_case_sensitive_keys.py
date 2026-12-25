"""Keys preserve namespace identity case in evaluation, preview, creation and RLS."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.impact import LookupResolver
from backend.modules.permissions.data_access.key_resolver import KeyResolver
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.data_access.vocabulary import (
    ValueNormalizer,
    VocabularyNotFound,
    create_dimension,
    create_key,
)
from backend.tests.support.data_access import access_fixture as access_fixture


def test_comparison_modes_are_exact_consistent_and_immutable(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        dimension = create_dimension(
            session, f.project, kind="scope", key="identity", name="Identity", case_sensitive=True
        )
        upper = create_key(session, f.project, dimension.id, value="https://example.test/Private")
        lower = create_key(session, f.project, dimension.id, value="https://example.test/private")
        assert upper.id != lower.id
        requested = {dimension.id: (upper.value, lower.value)}
        assert KeyResolver(session, f.project)(requested)[dimension.id] == {upper.id, lower.id}
        assert LookupResolver(session, f.project)(requested)[dimension.id] == {upper.id, lower.id}
        assert KeyResolver(session, f.project)({f.dimension: ("  FIRST ",)})[f.dimension] == {
            f.first
        }
        assert LookupResolver(session, f.project)({f.dimension: ("  FIRST ",)})[f.dimension] == {
            f.first
        }
        with pytest.raises(VocabularyNotFound):
            ValueNormalizer(session, uuid.uuid4())(dimension.id, upper.value)
        session.commit()
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError, match="comparison mode is immutable"):
            session.execute(
                text("UPDATE access_dimensions SET case_sensitive=false WHERE id=:id"),
                {"id": dimension.id},
            )


def test_saved_direct_access_retains_exact_case_before_and_after_application(
    owner_engine, access_fixture
):
    from backend.modules.permissions.data_access.authority import Actor
    from backend.modules.permissions.data_access.direct_grants import (
        configured_direct,
        set_direct_grants,
    )
    from backend.tests.integration.access.test_access_rules_engine import _run

    f = access_fixture
    with Session(owner_engine) as session:
        dimension = create_dimension(
            session,
            f.project,
            kind="scope",
            key="exact-direct",
            name="Exact direct",
            case_sensitive=True,
        )
        upper = create_key(session, f.project, dimension.id, value="https://example.test/Private")
        lower = create_key(session, f.project, dimension.id, value="https://example.test/private")
        set_direct_grants(
            session,
            f.project,
            Actor(uuid.UUID(f.principal.principal_id), administrator=True),
            "user",
            f.principal.principal_id,
            key_ids=frozenset({upper.id}),
            dimension_ids=frozenset(),
            clearance_ids=frozenset(),
            label="Reviewed direct key",
        )
        saved = configured_direct(session, f.project, "user", f.principal.principal_id)
        assert saved["key_ids"] == [upper.id]
        assert lower.id not in saved["key_ids"]
        assert saved["pending"]
        session.commit()
    _run(owner_engine)
    with Session(owner_engine) as session:
        applied = configured_direct(session, f.project, "user", f.principal.principal_id)
        assert applied["key_ids"] == [upper.id]
        assert not applied["pending"]


def test_case_distinct_scope_keys_cannot_unlock_each_other(engine, owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        dimension = create_dimension(
            session, f.project, kind="scope", key="identity", name="Identity", case_sensitive=True
        )
        upper = create_key(session, f.project, dimension.id, value="https://example.test/Private")
        lower = create_key(session, f.project, dimension.id, value="https://example.test/private")
        entity = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Person"
        )
        session.add(entity)
        session.flush()
        target = entity.id
        required = intern_requirements(
            session,
            f.project,
            AccessRequirements(
                scopes=frozenset({ScopeRequirement(dimension.id, frozenset({upper.id}))})
            ),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": required, "id": target},
        )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[lower.id],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": target}) is None
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[upper.id],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            session.scalar(text("SELECT id FROM entities WHERE id=:id"), {"id": target}) == target
        )


def test_constant_rule_authority_cannot_substitute_a_case_distinct_key(
    owner_engine, access_fixture
):
    from backend.modules.permissions.data_access.authority import Actor, AuthorityRequired
    from backend.modules.permissions.data_access.rule_store import create_rule
    from backend.modules.permissions.data_access.rules import (
        ConstantValues,
        GrantRule,
        GrantScope,
        PrincipalSelector,
    )

    f = access_fixture
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE users SET tenant_id=:t WHERE id=:u"),
            {"t": f.tenant, "u": f.principal.principal_id},
        )
        dimension = create_dimension(
            session,
            f.project,
            kind="scope",
            key="case-authority",
            name="Case authority",
            case_sensitive=True,
        )
        upper = create_key(session, f.project, dimension.id, value="https://example.test/Private")
        lower = create_key(session, f.project, dimension.id, value="https://example.test/private")
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id,project_id,"
                "dimension_id,key_id,holder_kind,holder_id,may_grant) VALUES "
                "(:t,:p,:d,:k,'user',:u,true)"
            ),
            {
                "t": f.tenant,
                "p": f.project,
                "d": dimension.id,
                "k": lower.id,
                "u": f.principal.principal_id,
            },
        )
        actor = Actor(uuid.UUID(f.principal.principal_id))

        def rule(value):
            return GrantRule(
                selector=PrincipalSelector(
                    source="direct", principal_kind="user", principal_id=f.principal.principal_id
                ),
                scopes=(
                    GrantScope(dimension_id=dimension.id, values=ConstantValues(values=(value,))),
                ),
            )

        with pytest.raises(AuthorityRequired):
            create_rule(session, f.project, actor, name="Wrong case", rule=rule(upper.value))
        saved = create_rule(session, f.project, actor, name="Correct case", rule=rule(lower.value))
        needs = session.scalar(
            text("SELECT needs FROM lodge_private.access_input_policies WHERE rule_id=:r"),
            {"r": saved.id},
        )
        assert needs == [{"action": "grant", "dimension": str(dimension.id), "key": str(lower.id)}]
