"""A runtime credential cannot mint, widen or retain metadata administration."""

import json
import time
import uuid
from contextlib import contextmanager

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions.data_access.admin_writes import (
    authorize_admin_read,
    authorize_admin_transaction,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.database_roles import owner_role
from backend.tests.support.historical_access import at_access_revision, migration_config
from backend.tests.support.tenants import add_tenant


def _attach_tenant(owner_engine, f):
    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET tenant_id=:t WHERE id=:id"),
            {"t": f.tenant, "id": f.principal.principal_id},
        )
    return f


@pytest.fixture
def person(owner_engine, access_fixture):
    return _attach_tenant(owner_engine, access_fixture)


@contextmanager
def _runtime(engine, f):
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        yield session


def _dimension(session, f, ident):
    session.execute(
        text(
            "INSERT INTO access_dimensions(id,tenant_id,project_id,kind,key,name) "
            "VALUES (:id,:tenant,:project,'scope',:name,:name)"
        ),
        {"id": ident, "tenant": f.tenant, "project": f.project, "name": str(ident)},
    )


def _submit(session, receipt):
    session.execute(
        text("SELECT lodge_authorize_access_admin(:p,:s)"), {"p": receipt[0], "s": receipt[1]}
    )


def _receipt(session, f, ident, **changes):
    payload = {
        "project": str(f.project),
        "tenant": str(f.tenant) if f.tenant else None,
        "actor": f.principal.principal_id,
        "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
        "operation": "vocabulary",
        "targets": [str(ident)],
        **changes,
    }
    return sign_auth_assertion("lodge-db:access-admin", payload)


def test_runtime_needs_exact_operation_and_target(engine, person):
    f = person
    intended, other = uuid.uuid4(), uuid.uuid4()
    with _runtime(engine, f) as session:
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _dimension(session, f, intended)
        assert error.value.orig.pgcode == "42501"
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="rules",
            targets=[str(intended)],
        )
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _dimension(session, f, intended)
        assert error.value.orig.pgcode == "42501"
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="vocabulary",
            targets=[str(intended)],
        )
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _dimension(session, f, other)
        assert error.value.orig.pgcode == "42501"
        _dimension(session, f, intended)
        session.commit()


@pytest.mark.parametrize("changed", ["signature", "actor", "project", "tenant", "transaction"])
def test_forged_or_foreign_receipt_is_refused(engine, person, changed):
    f = person
    with _runtime(engine, f) as session:
        changes = {changed: str(uuid.uuid4())} if changed != "signature" else {}
        payload, signature = _receipt(session, f, uuid.uuid4(), **changes)
        if changed == "signature":
            signature = "0" * 64
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _submit(session, (payload, signature))
        assert error.value.orig.pgcode == "42501"


def test_receipt_cannot_be_replayed_or_reused_after_commit(engine, person):
    f = person
    ident = uuid.uuid4()
    with _runtime(engine, f) as session:
        receipt = _receipt(session, f, ident)
        _submit(session, receipt)
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _submit(session, receipt)
        assert error.value.orig.pgcode == "42501"
        assert session.scalar(
            text("SELECT lodge_access_admin_write_allowed(:p,'vocabulary',:id)"),
            {"p": f.project, "id": str(ident)},
        )
        session.commit()
        assert not session.scalar(
            text("SELECT lodge_access_admin_write_allowed(:p,'vocabulary',:id)"),
            {"p": f.project, "id": str(ident)},
        )
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _submit(session, receipt)
        assert error.value.orig.pgcode == "42501"


def test_unsigned_context_and_private_table_access_grant_nothing(engine, person):
    f = person
    with _runtime(engine, f) as session:
        session.execute(
            text("SELECT set_config('lodge.access_admin_project',:p,true)"), {"p": str(f.project)}
        )
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _dimension(session, f, uuid.uuid4())
        assert error.value.orig.pgcode == "42501"
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            session.execute(text("SELECT * FROM lodge_private.access_admin_receipts"))
        assert error.value.orig.pgcode == "42501"
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            session.execute(text("SELECT lodge_private.register_access_authorization('{}','user')"))
        assert error.value.orig.pgcode == "42501"


def test_job_receipt_allows_cancel_but_not_worker_input_or_result_forgery(engine, person):
    f = person
    job = uuid.uuid4()
    with _runtime(engine, f) as session:
        authorize_admin_read(session, f.project, uuid.UUID(f.principal.principal_id))
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="jobs",
            targets=[str(job)],
        )
        session.execute(
            text(
                "INSERT INTO access_work(id,tenant_id,project_id,kind,requested_by,payload) "
                "VALUES (:id,:t,:p,'check_access',:actor,CAST(:payload AS jsonb))"
            ),
            {
                "id": job,
                "t": f.tenant,
                "p": f.project,
                "actor": f.principal.principal_id,
                "payload": json.dumps({"principal": f.principal.principal_id}),
            },
        )
        for assignment in (
            "payload='{}'::jsonb",
            "status='succeeded'",
            "rule_id=gen_random_uuid()",
        ):
            with pytest.raises(DBAPIError) as error, session.begin_nested():
                session.execute(
                    text(f"UPDATE access_work SET {assignment} WHERE id=:id"), {"id": job}
                )
            assert error.value.orig.pgcode == "42501"

        assert (
            session.execute(
                text("UPDATE access_work SET status='cancelled',finished_at=now() WHERE id=:id"),
                {"id": job},
            ).rowcount
            == 1
        )
        assert (
            session.execute(text("DELETE FROM access_work WHERE id=:id"), {"id": job}).rowcount == 0
        )
        session.commit()


def test_metadata_read_requires_admitted_project_read(engine, person):
    f = person
    with _runtime(engine, f) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_dimensions WHERE project_id=:p"), {"p": f.project}
            )
            == 0
        )
        authorize_admin_read(session, f.project, uuid.UUID(f.principal.principal_id))
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_dimensions WHERE project_id=:p"), {"p": f.project}
            )
            == 2
        )
        session.commit()
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_dimensions WHERE project_id=:p"), {"p": f.project}
            )
            == 0
        )


def test_rule_receipt_cannot_write_actual_grants_or_assert_verified_claims(engine, person):
    f = person
    with _runtime(engine, f) as session:
        authorize_admin_read(session, f.project, uuid.UUID(f.principal.principal_id))
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="rules",
            targets=[str(uuid.uuid4())],
        )
        for statement in (
            "INSERT INTO access_principal_grants(tenant_id,project_id,principal_kind,principal_id,"
            "source_kind,source_id,key_id) VALUES (:t,:p,'user',:actor,'direct',:source,:key)",
            "INSERT INTO principal_verified_claims(tenant_id,principal_kind,principal_id,"
            "issuer,claims) "
            "VALUES (:t,'user',:actor,'fake-issuer','{}'::jsonb)",
        ):
            with pytest.raises(DBAPIError) as error, session.begin_nested():
                session.execute(
                    text(statement),
                    {
                        "t": f.tenant,
                        "p": f.project,
                        "actor": f.principal.principal_id,
                        "source": uuid.uuid4(),
                        "key": f.first,
                    },
                )
            assert error.value.orig.pgcode == "42501"


@pytest.mark.parametrize("invalidated", ["expiry", "deactivated", "tenant"])
def test_admitted_receipt_stops_when_identity_or_expiry_changes(engine, person, invalidated):
    f = person
    ident = uuid.uuid4()
    with _runtime(engine, f) as session:
        _submit(session, _receipt(session, f, ident))
        with owner_role(session):
            if invalidated == "expiry":
                session.execute(
                    text(
                        "UPDATE lodge_private.access_admin_receipts "
                        "SET expires_at=now()-interval '1 second'"
                    )
                )
            elif invalidated == "deactivated":
                session.execute(
                    text("UPDATE users SET is_active=false WHERE id=:id"),
                    {"id": f.principal.principal_id},
                )
            else:
                session.execute(
                    text("UPDATE users SET tenant_id=:t WHERE id=:id"),
                    {"t": add_tenant(session), "id": f.principal.principal_id},
                )
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _dimension(session, f, ident)
        assert error.value.orig.pgcode == "42501"


def test_service_account_receipt_is_limited_to_library_operations(engine, person):
    f = person
    account = uuid.uuid4()
    principal = AccessPrincipal("service_account", str(account))
    with tenant_scope(f.tenant), principal_scope(principal), Session(engine) as session:
        with owner_role(session):
            session.execute(
                text(
                    "INSERT INTO service_accounts(id,tenant_id,name,created_by) "
                    "VALUES (:id,:t,'Library probe',:u)"
                ),
                {"id": account, "t": f.tenant, "u": f.principal.principal_id},
            )
        payload = {
            "project": str(f.project),
            "tenant": str(f.tenant),
            "actor": str(account),
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
            "operation": "library.move",
            "targets": ["args:exact-operation-digest"],
            "exp": int(time.time()) + 20,
        }
        # The human-only public receiver cannot be used by a machine identity.
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            _submit(
                session,
                sign_auth_assertion(
                    "lodge-db:access-admin",
                    {key: value for key, value in payload.items() if key != "exp"},
                ),
            )
        assert error.value.orig.pgcode == "42501"
        with owner_role(session):
            for operation in ("read", "vocabulary", "rules"):
                with pytest.raises(DBAPIError) as error, session.begin_nested():
                    session.execute(
                        text(
                            "SELECT lodge_private.register_access_authorization("
                            "CAST(:p AS jsonb),'service_account')"
                        ),
                        {"p": json.dumps(payload | {"operation": operation})},
                    )
                assert error.value.orig.pgcode == "42501"
            # Fixture for a trusted Library receiver's exact scope.
            session.execute(
                text(
                    "SELECT lodge_private.register_access_authorization("
                    "CAST(:p AS jsonb),'service_account')"
                ),
                {"p": json.dumps(payload)},
            )
        assert session.scalar(
            text("SELECT lodge_access_admin_write_allowed(:p,'library.move',:target)"),
            {"p": f.project, "target": payload["targets"][0]},
        )
        for operation, target in (("rules", payload["targets"][0]), ("library.move", "args:other")):
            assert not session.scalar(
                text("SELECT lodge_access_admin_write_allowed(:p,:op,:target)"),
                {"p": f.project, "op": operation, "target": target},
            )
        with owner_role(session):
            session.execute(
                text("UPDATE service_accounts SET deactivated_at=now() WHERE id=:id"),
                {"id": account},
            )
        assert not session.scalar(
            text("SELECT lodge_access_admin_write_allowed(:p,'library.move',:target)"),
            {"p": f.project, "target": payload["targets"][0]},
        )


@pytest.mark.parametrize("classified", [False, True])
@at_access_revision("0696")
def test_downgrade_is_closed_or_refuses_active_classifications(
    engine, owner_engine, access_fixture, classified
):
    # Later revisions refuse in-place reversal, so 0696's own downgrade runs
    # in a disposable database that starts at this revision.
    f = _attach_tenant(owner_engine, access_fixture)
    config = migration_config(owner_engine)
    if classified:
        with owner_engine.begin() as connection:
            connection.execute(
                text("SELECT lodge_intern_access_tuple(:p,CAST(:scopes AS jsonb),'{}'::uuid[])"),
                {
                    "p": f.project,
                    "scopes": json.dumps(
                        [{"dimension_id": str(f.dimension), "acceptable_keys": [str(f.first)]}]
                    ),
                },
            )
        with pytest.raises(RuntimeError, match="cannot remove"):
            command.downgrade(config, "0695")
        with owner_engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0696"
            assert connection.scalar(
                text("SELECT EXISTS(SELECT 1 FROM access_tuples WHERE project_id=:p)"),
                {"p": f.project},
            )
    else:
        command.downgrade(config, "0695")
        with _runtime(engine, f) as session:
            assert session.scalar(text("SELECT count(*) FROM access_dimensions")) == 0
            with pytest.raises(DBAPIError) as error, session.begin_nested():
                _dimension(session, f, uuid.uuid4())
            assert error.value.orig.pgcode == "42501"


def test_explicit_retry_preserves_generation_and_cannot_reuse_an_old_worker(engine, person):
    from backend.modules.permissions.data_access import work

    f = person
    identifier = uuid.uuid4()
    with _runtime(engine, f) as session:
        with owner_role(session):
            session.execute(
                text(
                    "INSERT INTO access_work(id,tenant_id,project_id,kind,status,attempts) "
                    "VALUES(:id,:t,:p,'check_access','cancelled',3)"
                ),
                {"id": identifier, "t": f.tenant, "p": f.project},
            )
        authorize_admin_read(session, f.project, uuid.UUID(f.principal.principal_id))
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="jobs",
            targets=[str(identifier)],
        )
        assert work.retry(session, f.project, identifier)
        assert session.execute(
            text("SELECT attempts,retry_attempt_base,status FROM access_work WHERE id=:id"),
            {"id": identifier},
        ).one() == (3, 3, "queued")
        with pytest.raises(DBAPIError) as error, session.begin_nested():
            session.execute(
                text("UPDATE access_work SET attempts=0 WHERE id=:id"), {"id": identifier}
            )
        assert error.value.orig.pgcode == "42501"


def _stage_generation(session, f, root):
    generation = session.scalar(
        text(
            "SELECT lodge_private.stage_access_generation('subject',:root,:tenant,:project,"
            "'{}','{}',:actor,true)"
        ),
        {"root": root, "tenant": f.tenant, "project": f.project, "actor": f.principal.principal_id},
    )
    return session.scalar(
        text("SELECT work_id FROM lodge_private.access_source_generations WHERE id=:id"),
        {"id": generation},
    )


def test_retry_refuses_source_propagation_that_is_superseded_or_published(engine, person):
    from backend.modules.permissions.data_access import work

    f = person
    root = uuid.uuid4()
    with _runtime(engine, f) as session:
        with owner_role(session):
            superseded = _stage_generation(session, f, root)
            current = _stage_generation(session, f, root)
            published = _stage_generation(session, f, uuid.uuid4())
            jobs = [superseded, current, published]
            session.execute(
                text("UPDATE access_work SET status='cancelled' WHERE id = ANY(:ids)"),
                {"ids": [current, published]},
            )
            session.execute(
                text(
                    "UPDATE lodge_private.access_source_generations SET published_at=now() "
                    "WHERE work_id=:id"
                ),
                {"id": published},
            )
        authorize_admin_read(session, f.project, uuid.UUID(f.principal.principal_id))
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="jobs",
            targets=[str(job) for job in jobs],
        )

        # Staging the newer generation cancelled this job, so only the
        # generation check stands between it and a retry.
        assert (
            session.scalar(text("SELECT status FROM access_work WHERE id=:id"), {"id": superseded})
            == "cancelled"
        )
        assert not work.retry(session, f.project, superseded)
        assert not work.retry(session, f.project, published)
        assert work.retry(session, f.project, current)
        assert (
            session.scalar(text("SELECT status FROM access_work WHERE id=:id"), {"id": current})
            == "queued"
        )


def test_retry_generation_check_answers_only_for_an_admitted_job(engine, person):
    f = person
    with _runtime(engine, f) as session:
        with owner_role(session):
            job = _stage_generation(session, f, uuid.uuid4())
        check = text("SELECT lodge_access_retry_generation_current(:id)")
        assert session.scalar(check, {"id": job}) is False
        authorize_admin_read(session, f.project, uuid.UUID(f.principal.principal_id))
        authorize_admin_transaction(
            session,
            f.project,
            uuid.UUID(f.principal.principal_id),
            operation="jobs",
            targets=[str(job)],
        )
        assert session.scalar(check, {"id": job}) is True


def test_project_read_receipt_reveals_only_the_named_principals_claims(
    engine, owner_engine, person
):
    from backend.modules.permissions.data_access.admin_writes import (
        authorize_principal_claims_read,
    )

    f = person
    named, other = str(uuid.uuid4()), str(uuid.uuid4())
    with owner_engine.begin() as connection:
        for principal in (named, other):
            connection.execute(
                text(
                    "INSERT INTO principal_verified_claims(tenant_id,principal_kind,principal_id,"
                    "issuer,claims) VALUES (:t,'user',:id,'https://idp.example.test',"
                    '\'{"department":"payroll"}\'::jsonb)'
                ),
                {"t": f.tenant, "id": principal},
            )
    query = text(
        "SELECT principal_id FROM principal_verified_claims WHERE tenant_id=:t "
        "AND principal_id = ANY(:ids)"
    )
    try:
        with _runtime(engine, f) as session:
            authorize_admin_read(session, f.project, uuid.UUID(f.principal.principal_id))
            assert session.scalars(query, {"t": f.tenant, "ids": [named, other]}).all() == []
            authorize_principal_claims_read(
                session, f.project, uuid.UUID(f.principal.principal_id), "user", named
            )
            assert session.scalars(query, {"t": f.tenant, "ids": [named, other]}).all() == [named]
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM principal_verified_claims WHERE principal_id = ANY(:ids)"),
                {"ids": [named, other]},
            )
