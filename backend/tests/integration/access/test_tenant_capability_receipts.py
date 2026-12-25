"""A tenant capability receipt admits a tenant's projects to one person, in one transaction.

The receipt is registered by a database function that accepts only a payload signed by
the server (agent SQL running as the runtime role cannot sign), for the stamped person,
the stamped tenant and the current transaction, and only while the person still holds the
capability. Everything else is refused when called directly as the runtime role.
"""

from __future__ import annotations

import contextvars
import json
import threading
import uuid
from collections.abc import Iterator

import pytest
from psycopg2.errors import InsufficientPrivilege
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions.data_access.tenant_read import (
    AUDIENCE,
    TenantCapabilityRevoked,
)
from backend.tests.support.project_read_world import (
    ProjectReadWorld,
    add_role,
    add_tenant_grant,
    project_read_world,
)
from backend.tests.support.tenant_receipts import reading_as

pytestmark = pytest.mark.integration

CAPABILITY = "tenant.asset.manage"
CALL = text("SELECT lodge_authorize_tenant_capability_read(:payload, :signature)")


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with project_read_world(owner_engine) as built:
        yield built


@pytest.fixture
def holder(owner_engine: Engine, world: ProjectReadWorld) -> uuid.UUID:
    """A person of the tenant, a member of no project, holding only CAPABILITY."""
    role = uuid.uuid4()
    with owner_engine.begin() as connection:
        add_role(
            connection, role, world.tenant, scope="tenant", capabilities=[CAPABILITY], reads=False
        )
        add_tenant_grant(connection, world.tenant, role, user=world.stranger)
        for project, tenant, label in (
            (world.project_a, world.tenant, "a"),
            (world.foreign, world.other_tenant, "foreign"),
        ):
            connection.execute(
                text(
                    "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
                    "created_at, updated_at) VALUES (gen_random_uuid(), :p, :t, 'person', :n, "
                    "now(), now())"
                ),
                {"p": project, "t": tenant, "n": f"Receipt {label}"},
            )
    yield world.stranger
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM tenant_role_grants WHERE role_id = :r"), {"r": role})
        connection.execute(text("DELETE FROM role_definitions WHERE id = :r"), {"r": role})


def _names(session: Session) -> set[str]:
    return {row[0] for row in session.execute(text("SELECT canonical_name FROM entities"))}


def _signed(
    session: Session,
    actor: uuid.UUID,
    tenant: uuid.UUID | None,
    capability: str,
    transaction: str | None = None,
) -> tuple[str, str]:
    return sign_auth_assertion(
        AUDIENCE,
        {
            "actor": str(actor),
            "tenant": str(tenant) if tenant else None,
            "capability": capability,
            "transaction": transaction
            or session.execute(text("SELECT pg_current_xact_id()::text")).scalar(),
        },
    )


def _scope(w: ProjectReadWorld, person: uuid.UUID, tenant: uuid.UUID | None = None):
    from contextlib import ExitStack

    stack = ExitStack()
    stack.enter_context(tenant_scope(tenant or w.tenant))
    stack.enter_context(principal_scope(AccessPrincipal("user", str(person))))
    return stack


def test_a_receipt_opens_the_tenants_projects_for_the_routes_transactions_only(
    engine: Engine, world: ProjectReadWorld, holder: uuid.UUID
) -> None:
    with _scope(world, holder), Session(engine) as session:
        assert _names(session) == set()
        with reading_as(holder, CAPABILITY):
            # Every project of the tenant, and nothing of another tenant.
            assert _names(session) == {"Receipt a"}
            session.rollback()
            # The next transaction of the route registers its own receipt.
            assert _names(session) == {"Receipt a"}
            session.rollback()
        # A new transaction after the route reads only the person's own projects.
        assert _names(session) == set()


def test_the_receipt_does_not_follow_the_person_to_another_connection(
    engine: Engine, world: ProjectReadWorld, holder: uuid.UUID
) -> None:
    seen: dict[str, set[str]] = {}

    def elsewhere() -> None:
        # A thread starts with an empty context: it is not in the route.
        with _scope(world, holder), Session(engine) as other:
            seen["other"] = _names(other)
            other.rollback()

    with _scope(world, holder), reading_as(holder, CAPABILITY), Session(engine) as first:
        assert _names(first) == {"Receipt a"}
        thread = threading.Thread(target=elsewhere)
        thread.start()
        thread.join()
        assert _names(first) == {"Receipt a"}
        first.rollback()
    assert seen["other"] == set()


@pytest.mark.parametrize(
    "case",
    [
        "unsigned",
        "tampered",
        "another_transaction",
        "another_tenant",
        "capability_not_held",
        "another_actor",
        "no_tenant",
        "replayed",
    ],
)
def test_a_receipt_is_refused_unless_signed_for_this_person_tenant_transaction_and_capability(
    engine: Engine, world: ProjectReadWorld, holder: uuid.UUID, case: str
) -> None:
    w = world
    with _scope(w, holder), Session(engine) as session:
        payload, signature = _signed(session, holder, w.tenant, CAPABILITY)
        if case == "unsigned":
            payload, signature = payload, "0" * 64
        elif case == "tampered":
            changed = json.loads(payload)
            changed["capability"] = "tenant.retention.manage"
            payload = json.dumps(changed, sort_keys=True, separators=(",", ":"))
        elif case == "another_transaction":
            payload, signature = _signed(session, holder, w.tenant, CAPABILITY, transaction="1")
        elif case == "another_tenant":
            payload, signature = _signed(session, holder, w.other_tenant, CAPABILITY)
        elif case == "capability_not_held":
            payload, signature = _signed(session, holder, w.tenant, "tenant.retention.manage")
        elif case == "another_actor":
            payload, signature = _signed(session, w.member, w.tenant, CAPABILITY)
        elif case == "no_tenant":
            payload, signature = _signed(session, holder, None, CAPABILITY)
        elif case == "replayed":
            session.execute(CALL, {"payload": payload, "signature": signature})
        with pytest.raises(DBAPIError) as refused:
            session.execute(CALL, {"payload": payload, "signature": signature})
        assert isinstance(refused.value.orig, InsufficientPrivilege), case
        session.rollback()
        assert _names(session) == set()


def test_a_signed_receipt_for_a_capability_since_lost_is_refused(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, holder: uuid.UUID
) -> None:
    with _scope(world, holder), Session(engine) as session:
        payload, signature = _signed(session, holder, world.tenant, CAPABILITY)
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM tenant_role_grants WHERE user_id = :u"), {"u": holder}
            )
        with pytest.raises(DBAPIError) as refused:
            session.execute(CALL, {"payload": payload, "signature": signature})
        assert isinstance(refused.value.orig, InsufficientPrivilege)
        session.rollback()


def test_losing_the_capability_ends_the_receipts_reach_at_the_next_statement(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, holder: uuid.UUID
) -> None:
    with _scope(world, holder), reading_as(holder, CAPABILITY), Session(engine) as session:
        assert _names(session) == {"Receipt a"}
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM tenant_role_grants WHERE user_id = :u"), {"u": holder}
            )
        assert _names(session) == set()
        session.rollback()


def test_a_person_without_the_capability_cannot_register_a_receipt_even_with_a_valid_signature(
    engine: Engine, world: ProjectReadWorld, holder: uuid.UUID
) -> None:
    # The server never signs for them, but if a payload existed the database would still refuse.
    with _scope(world, world.member), Session(engine) as session:
        payload, signature = _signed(session, world.member, world.tenant, CAPABILITY)
        with pytest.raises(DBAPIError) as refused:
            session.execute(CALL, {"payload": payload, "signature": signature})
        assert isinstance(refused.value.orig, InsufficientPrivilege)
        session.rollback()


def test_a_deployment_administrator_receipt_spans_tenants_only_with_no_tenant_in_scope(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld
) -> None:
    system = uuid.uuid4()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (id, tenant_id, email, display_name, is_admin, "
                "force_password_change, created_at, updated_at) "
                "VALUES (:id, NULL, :e, 'System', true, false, now(), now())"
            ),
            {"id": system, "e": f"projread-{system}@test.local"},
        )
        connection.execute(
            text(
                "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
                "created_at, updated_at) VALUES (gen_random_uuid(), :p, :t, 'person', 'Span', "
                "now(), now())"
            ),
            {"p": world.foreign, "t": world.other_tenant},
        )
    try:
        with (
            principal_scope(AccessPrincipal("user", str(system))),
            tenant_scope(None),
            reading_as(system, CAPABILITY),
            Session(engine) as session,
        ):
            assert "Span" in _names(session)
            session.rollback()
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM entities WHERE canonical_name = 'Span'"))


def test_a_tenant_receipt_does_not_read_a_project_with_no_tenant(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, holder: uuid.UUID
) -> None:
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
                "created_at, updated_at) VALUES (gen_random_uuid(), :p, NULL, 'person', "
                "'Receipt legacy', now(), now())"
            ),
            {"p": world.legacy},
        )
    with _scope(world, holder), reading_as(holder, CAPABILITY), Session(engine) as session:
        assert _names(session) == {"Receipt a"}
        session.rollback()


def test_the_receipt_scope_does_not_outlive_the_route_or_follow_the_request_to_other_workers(
    engine: Engine, world: ProjectReadWorld, holder: uuid.UUID
) -> None:
    seen: dict[str, set[str]] = {}

    def other_worker() -> None:
        with _scope(world, holder), Session(engine) as session:
            seen["thread"] = _names(session)
            session.rollback()

    with _scope(world, holder):
        with reading_as(holder, CAPABILITY):
            with Session(engine) as session:
                assert _names(session) == {"Receipt a"}
                session.rollback()
            # A fresh thread starts with an empty context, so it is not given the receipt.
            thread = threading.Thread(target=other_worker)
            thread.start()
            thread.join()
        # The scope ended with the route: the next request on this worker reads its own projects.
        with Session(engine) as session:
            assert _names(session) == set()
            session.rollback()
    assert seen["thread"] == set()


def test_a_copied_context_of_a_finished_scope_carries_no_receipt(
    engine: Engine, world: ProjectReadWorld, holder: uuid.UUID
) -> None:
    with _scope(world, holder):
        with reading_as(holder, CAPABILITY):
            pass
        context = contextvars.copy_context()

        def read() -> set[str]:
            with Session(engine) as session:
                names = _names(session)
                session.rollback()
                return names

        assert context.run(read) == set()


def test_a_session_for_another_principal_inside_the_scope_gets_no_receipt(
    engine: Engine, world: ProjectReadWorld, holder: uuid.UUID
) -> None:
    with tenant_scope(world.tenant), reading_as(holder, CAPABILITY):
        for other in (world.member_without_read, world.foreign_member):
            with principal_scope(AccessPrincipal("user", str(other))), Session(engine) as session:
                assert "Receipt a" not in _names(session), other
                session.rollback()
        with (
            principal_scope(AccessPrincipal("service_account", str(holder))),
            Session(engine) as session,
        ):
            assert "Receipt a" not in _names(session)
            session.rollback()
        with principal_scope(AccessPrincipal("user", str(holder))), Session(engine) as session:
            assert _names(session) == {"Receipt a"}
            session.rollback()


def test_a_capability_revoked_before_the_first_statement_refuses_the_receipt(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, holder: uuid.UUID
) -> None:
    with _scope(world, holder), reading_as(holder, CAPABILITY), Session(engine) as session:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM tenant_role_grants WHERE user_id = :u"), {"u": holder}
            )
        with pytest.raises(TenantCapabilityRevoked) as refused:
            _names(session)
        assert str(refused.value) == f"This action requires the {CAPABILITY} capability"
        session.rollback()
