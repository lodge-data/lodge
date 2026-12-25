"""The signed administrator exception bypasses record rules within a fixed scope."""

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.tenants.tenants import Tenant
from backend.modules.assets.types import AssetKind
from backend.modules.compliance.admin_export import build_admin_export
from backend.modules.permissions.data_access.contributions import set_source_contributions
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.historical_access import database_at_revision, migration_config

pytestmark = pytest.mark.integration


@pytest.fixture
def export_people(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session:
        other = Tenant(name="Other organization", slug=f"export-{uuid.uuid4()}")
        session.add(other)
        session.flush()
        operator = User(
            email=f"operator-{uuid.uuid4()}@example.test", display_name="Operator", is_admin=True
        )
        stranger = User(
            email=f"stranger-{uuid.uuid4()}@example.test",
            display_name="Other tenant",
            tenant_id=other.id,
            is_admin=True,
        )
        session.add_all([operator, stranger])
        session.commit()
        yield SimpleNamespace(operator=operator.id, stranger=stranger.id)
        for statement, params in (
            ("DELETE FROM tenant_role_grants WHERE user_id=:u", {"u": f.principal.principal_id}),
            ("DELETE FROM users WHERE id IN (:o,:s)", {"o": operator.id, "s": stranger.id}),
            (
                "DELETE FROM role_definitions WHERE tenant_id IN (:t,:other)",
                {"t": f.tenant, "other": other.id},
            ),
            ("DELETE FROM tenants WHERE id=:other", {"other": other.id}),
        ):
            session.execute(text(statement), params)
        session.commit()


def _actor(identifier):
    return AuthUser(user_id=str(identifier), email="admin@example.test", display_name="Export")


def _bundle(engine, actor, tenant, mode, target, cap=100):
    with (
        tenant_scope(tenant),
        principal_scope(AccessPrincipal("user", str(actor))),
        Session(engine) as s,
    ):
        return build_admin_export(
            s, actor=_actor(actor), mode=mode, target=target, max_rows_per_table=cap
        )


def test_export_includes_restricted_records_and_protected_values(
    owner_engine, engine, access_fixture, export_people
):
    f = access_fixture
    with Session(owner_engine) as s:
        left = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Hidden record",
            properties={"secret": 29, "public": 4},
            context_summary="Protected summary",
        )
        right = Entity(
            project_id=f.project,
            tenant_id=f.tenant,
            entity_type="record",
            canonical_name="Other endpoint",
        )
        s.add_all([left, right])
        s.flush()
        edge = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=left.id,
            to_entity_id=right.id,
            relationship_type="related",
            properties={"secret": "protected"},
        )
        s.add(edge)
        s.flush()
        identifiers = (left.id, right.id, edge.id)
        required = AccessRequirements(markings=frozenset({f.marking}))
        tuple_id = intern_requirements(s, f.project, required)
        for kind, identifier in (("entity", left.id), ("relationship", edge.id)):
            s.execute(
                text(
                    "SELECT lodge_private.set_access_field_contribution(:p,'direct',:s,"
                    ":kind,:id,'secret',:tuple)"
                ),
                {
                    "p": f.project,
                    "s": uuid.uuid4(),
                    "kind": kind,
                    "id": identifier,
                    "tuple": tuple_id,
                },
            )
        set_source_contributions(
            s,
            f.project,
            source_kind="direct",
            source_id=uuid.uuid4(),
            contributions=[(AssetKind.ENTITY, left.id, required)],
        )
        s.commit()
        assert s.scalar(text("SELECT properties FROM entities WHERE id=:id"), {"id": left.id}) == {
            "public": 4
        }
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as s:
        assert s.get(Entity, identifiers[0]) is None
    bundle = _bundle(engine, export_people.operator, None, "tenant", f.tenant)
    entities = {row["id"]: row for row in bundle.sections["entities"]["rows"]}
    assert entities[str(identifiers[0])]["properties"] == {"secret": 29, "public": 4}
    assert entities[str(identifiers[0])]["context_summary"] == "Protected summary"
    relationships = bundle.sections["entity_relationships"]["rows"]
    assert relationships[0]["properties"] == {"secret": "protected"}
    capped = _bundle(engine, export_people.operator, None, "tenant", f.tenant, cap=1)
    assert capped.sections["entities"]["count"] == 1
    assert capped.sections["entities"]["truncated"] and capped.truncated_any


def test_authority_is_live_and_cannot_cross_tenants(
    owner_engine, engine, access_fixture, export_people
):
    f = access_fixture
    actor = uuid.UUID(f.principal.principal_id)
    with pytest.raises(HTTPException) as rejected:
        _bundle(engine, actor, f.tenant, "user", actor)
    assert rejected.value.status_code == 403
    with Session(owner_engine) as s:
        role = RoleDefinition(
            tenant_id=f.tenant,
            scope="tenant",
            key="export-governance",
            name="Export governance",
            capabilities=["tenant.governance.manage"],
        )
        s.add(role)
        s.flush()
        s.add(TenantRoleGrant(tenant_id=f.tenant, user_id=actor, role_id=role.id))
        s.commit()
    assert _bundle(engine, actor, f.tenant, "user", actor).sections["user"]["count"] == 1
    for principal, scope, mode, target in (
        (actor, f.tenant, "tenant", f.tenant),
        (export_people.stranger, f.tenant, "user", actor),
        (export_people.operator, f.tenant, "tenant", f.tenant),
        (actor, uuid.uuid4(), "user", actor),
    ):
        with pytest.raises(HTTPException) as denied:
            _bundle(engine, principal, scope, mode, target)
        assert denied.value.status_code == 403
    with Session(owner_engine) as s:
        s.execute(text("DELETE FROM tenant_role_grants WHERE user_id=:u"), {"u": actor})
        s.commit()
    with pytest.raises(HTTPException):
        _bundle(engine, actor, f.tenant, "user", actor)


@pytest.mark.parametrize("extra", [{"table": "users"}, {"columns": ["hashed_password"]}])
def test_signed_request_cannot_choose_tables_or_columns(
    engine, access_fixture, export_people, extra
):
    actor = export_people.operator
    with (
        tenant_scope(None),
        principal_scope(AccessPrincipal("user", str(actor))),
        Session(engine) as s,
    ):
        payload, signature = sign_auth_assertion(
            "lodge-db:admin-export",
            {
                "actor": str(actor),
                "tenant": None,
                "transaction": s.scalar(text("SELECT pg_current_xact_id()::text")),
                "mode": "tenant",
                "target": str(access_fixture.tenant),
                "max_rows": 10,
                **extra,
            },
        )
        with pytest.raises(DBAPIError) as denied:
            s.execute(
                text("SELECT lodge_admin_export(:payload,:signature)"),
                {"payload": payload, "signature": signature},
            )
        assert denied.value.orig.pgcode == "42501"


def test_runtime_cannot_rewrite_manifest(engine):
    with Session(engine) as s, pytest.raises(DBAPIError) as denied:
        s.execute(text("SELECT * FROM lodge_private.admin_export_manifest"))
    assert denied.value.orig.pgcode == "42501"


def test_export_preserves_declared_metadata_fields(
    owner_engine, engine, access_fixture, export_people
):
    from backend.models.communications.conversations import Conversation, Message
    from backend.models.documents.documents import Document

    f = access_fixture
    user = uuid.UUID(f.principal.principal_id)
    with Session(owner_engine) as session:
        document = Document(
            project_id=f.project,
            tenant_id=f.tenant,
            title="Metadata evidence",
            source_path="export/evidence",
            extra_metadata={"origin": "complete", "native_model_admissions": "customer metadata"},
        )
        conversation = Conversation(
            project_id=f.project, tenant_id=f.tenant, user_id=user, title="Export evidence"
        )
        session.add_all([document, conversation])
        session.flush()
        session.add(
            Message(
                conversation_id=conversation.id,
                tenant_id=f.tenant,
                role="user",
                content="Export evidence",
                metadata_json={
                    "origin": "complete",
                    "evidence": {"complete_value": "full metadata " * 1000},
                    "full_messages": [{"role": "system", "content": "server-only replay"}],
                    "model_session_state": {"replay": "server-only context"},
                    "native_model_admissions": {"receipt": "server-only native delegation"},
                },
            )
        )
        session.commit()
    bundle = _bundle(engine, export_people.operator, None, "tenant", f.tenant)
    assert bundle.sections["documents"]["rows"][0]["extra_metadata"] == {
        "origin": "complete",
        "native_model_admissions": "customer metadata",
    }
    # The tenant manifest excludes messages; its unrelated metadata remains complete.
    assert "messages" not in bundle.sections
    bundle = _bundle(engine, export_people.operator, None, "user", user)
    assert bundle.sections["messages"]["rows"][0]["metadata_json"] == {
        "origin": "complete",
        "evidence": {"complete_value": "full metadata " * 1000},
    }


@pytest.fixture
def custody_owner(database_url):
    """The schema at the revision that prepared the export's private message mask."""
    with database_at_revision(database_url, "0754b") as owner:
        yield owner


def test_preparation_and_downgrade_retain_only_the_private_message_mask(custody_owner):
    from alembic import command
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from backend.migrations.model_serving_schema_custody import (
        admin_export_definition,
        preserve_admin_export_privacy,
    )

    def catalog():
        with custody_owner.connect() as connection:
            return dict(
                connection.execute(
                    text(
                        "SELECT oid,prosrc,proowner,proacl,prosecdef,proconfig "
                        "FROM pg_proc WHERE oid="
                        "'public.lodge_admin_export(text,text)'::regprocedure"
                    )
                )
                .mappings()
                .one()
            )

    config = migration_config(custody_owner)
    old_mask = "ARRAY[''full_messages'',''model_session_state'']::text[]"
    private_mask = (
        "ARRAY[''full_messages'',''model_session_state'',''native_model_admissions'']::text[]"
    )
    command.downgrade(config, "0754")
    with custody_owner.begin() as connection:
        connection.execute(text(admin_export_definition(guarded=False)))
    original = catalog()
    assert old_mask in original["prosrc"] and private_mask not in original["prosrc"]
    expected = original | {"prosrc": original["prosrc"].replace(old_mask, private_mask)}
    for operation, target in (
        (command.upgrade, "0754a"),
        (command.upgrade, "0754b"),
        (command.downgrade, "0754"),
        (command.upgrade, "0754a"),
        (command.upgrade, "0754b"),
    ):
        operation(config, target)
        assert catalog() == expected
        with custody_owner.connect() as connection:
            context = MigrationContext.configure(connection)
            with context.begin_transaction():
                preserve_admin_export_privacy(Operations(context))
                preserve_admin_export_privacy(Operations(context))
        assert catalog() == expected


def test_privacy_preparation_refuses_an_unknown_export_definition(custody_owner):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from backend.migrations.model_serving_schema_custody import (
        admin_export_definition,
        preserve_admin_export_privacy,
        verify_serving_schema,
    )

    expected = admin_export_definition()
    altered = expected.replace("cap NOT BETWEEN 1 AND 100000", "cap NOT BETWEEN 1 AND 99999")
    assert expected != altered
    with custody_owner.begin() as connection:
        connection.execute(text(altered))
    with custody_owner.connect() as connection:
        context = MigrationContext.configure(connection)
        with context.begin_transaction():
            operations = Operations(context)
            with pytest.raises(RuntimeError, match="Unexpected canonical administrative export"):
                preserve_admin_export_privacy(operations)
            with pytest.raises(RuntimeError, match="export privacy preparation is incomplete"):
                verify_serving_schema(operations)
            assert (
                connection.scalar(
                    text(
                        "SELECT prosrc FROM pg_proc WHERE oid="
                        "'public.lodge_admin_export(text,text)'::regprocedure"
                    )
                )
                == altered.split("$fn$")[1]
            )
