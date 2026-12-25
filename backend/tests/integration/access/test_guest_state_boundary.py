"""Runtime SQL cannot manufacture guests, credentials, verified links or consent."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.guests import (
    Guest,
    GuestConsent,
    GuestCredential,
    GuestGuardianship,
    GuestIdentity,
    GuestSession,
    GuestSignInLink,
    PrincipalRecordLink,
)
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration


def _guest(project, **values) -> Guest:
    return Guest(tenant_id=project.tenant_id, created_via="invite", **values)


def _refused(session: Session, operation) -> None:
    with pytest.raises(DBAPIError) as error, session.begin_nested():
        operation()
    assert error.value.orig.pgcode == "42501"
    assert "Guest state mutation is not authorized" in str(error.value.orig)


@pytest.mark.parametrize(
    "relation",
    [
        "guests",
        "guest_identities",
        "guest_sessions",
        "guest_credentials",
        "guest_sign_in_links",
        "guest_consents",
        "guest_guardianships",
        "principal_record_links",
    ],
)
def test_unscoped_runtime_inserts_cannot_mint_guest_authority(
    db_session: Session, project, normal_user, relation: str
) -> None:
    guest_id, other_id = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(timezone.utc)
    models = {
        "guests": _guest(project),
        "guest_identities": GuestIdentity(guest_id=guest_id, issuer="issuer", subject="subject"),
        "guest_sessions": GuestSession(
            guest_id=guest_id,
            app_workspace_id=other_id,
            token_hash="attacker-chosen",
            expires_at=now + timedelta(hours=1),
        ),
        "guest_credentials": GuestCredential(
            guest_id=guest_id,
            password_hash="attacker-chosen",
            totp_secret_encrypted="attacker-chosen",
            confirmed_at=now,
        ),
        "guest_sign_in_links": GuestSignInLink(
            guest_id=guest_id,
            app_workspace_id=other_id,
            token_hash="attacker-chosen",
            expires_at=now + timedelta(hours=1),
        ),
        "guest_consents": GuestConsent(
            guest_id=guest_id,
            granted_by_user_id=normal_user.id,
            statement="forged",
            granted_at=now,
            granted_by_identity=f"user:{normal_user.id}",
        ),
        "guest_guardianships": GuestGuardianship(
            minor_guest_id=guest_id, guardian_guest_id=other_id, relationship="parent"
        ),
        "principal_record_links": PrincipalRecordLink(
            project_id=project.id,
            principal_kind="guest",
            principal_id=str(guest_id),
            entity_id=other_id,
            identifier_kind="email",
            identifier_value="forged@example.test",
        ),
    }
    model = models[relation]
    model.tenant_id = project.tenant_id

    def insert():
        db_session.add(model)
        db_session.flush()

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
    ):
        _refused(db_session, insert)


def test_runtime_cannot_change_or_delete_a_guest_even_with_its_tenant_and_admin_context(
    db_session: Session, project, admin_user
) -> None:
    row = _guest(project, display_name="Protected", status="active")
    with owner_role(db_session):
        db_session.add(row)
        db_session.flush()
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        _refused(
            db_session,
            lambda: db_session.execute(
                text("UPDATE guests SET is_minor=false, status='active' WHERE id=:id"),
                {"id": row.id},
            ),
        )
        _refused(
            db_session,
            lambda: db_session.execute(text("DELETE FROM guests WHERE id=:id"), {"id": row.id}),
        )


def _admit(session: Session, project, actor, row: Guest) -> None:
    values = {attribute: getattr(row, attribute) for attribute in Guest.model_fields}
    values = json.loads(
        json.dumps(
            values,
            default=lambda value: value.isoformat() if isinstance(value, datetime) else str(value),
        )
    )
    payload, signature = sign_auth_assertion(
        "lodge-db:guest-state",
        {
            "purpose": "admin.guest",
            "table": "guests",
            "mutation": "insert",
            "id": str(row.id),
            "tenant": str(project.tenant_id),
            "actor_kind": "user",
            "actor": str(actor.id),
            "row": values,
        },
    )
    session.execute(
        text("SELECT lodge_authorize_guest_state(:payload, :signature)"),
        {"payload": payload, "signature": signature},
    )


def test_a_signed_guest_row_cannot_be_changed_or_reused_as_another_actor(
    db_session: Session, project, normal_user
) -> None:
    row = _guest(project, display_name="Original")
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
    ):
        _admit(db_session, project, normal_user, row)
        row.display_name = "Changed after authorization"
        _refused(db_session, lambda: (db_session.add(row), db_session.flush()))
        row.display_name = "Original"
        with principal_scope(AccessPrincipal("user", str(uuid.uuid4()))):
            _refused(db_session, lambda: (db_session.add(row), db_session.flush()))
        # The exact originally admitted state still works for its original actor.
        db_session.add(row)
        db_session.flush()


def test_expired_guest_row_receipts_refuse_a_later_mutation(
    db_session: Session, project, normal_user
) -> None:
    row = _guest(project, display_name="Original")
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
    ):
        _admit(db_session, project, normal_user, row)
        with owner_role(db_session):
            db_session.execute(
                text(
                    "UPDATE lodge_private.guest_state_receipts "
                    "SET expires_at=clock_timestamp()-interval '1 second'"
                )
            )
        _refused(db_session, lambda: (db_session.add(row), db_session.flush()))


def test_forged_guest_authorizations_and_private_receipts_are_refused(db_session: Session) -> None:
    for statement in [
        "SELECT lodge_authorize_guest_state('{}', repeat('0',64))",
        "SELECT * FROM lodge_private.guest_state_receipts",
    ]:
        with pytest.raises(DBAPIError) as error, db_session.begin_nested():
            db_session.execute(text(statement))
        assert error.value.orig.pgcode == "42501"


@pytest.mark.parametrize("timezone_name", ["UTC", "America/Chicago", "Asia/Kolkata"])
def test_signed_guest_audit_instants_work_in_every_database_timezone(
    db_session: Session,
    project,
    admin_user,
    timezone_name: str,
) -> None:
    from backend.modules.guests.admin import invite_guest, remove_guest, update_guest

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        db_session.execute(
            text("SELECT set_config('TimeZone', :zone, true)"), {"zone": timezone_name}
        )
        guest = invite_guest(
            db_session,
            email="timezone@example.test",
            display_name="Timezone",
            is_minor=False,
            created_by=admin_user.id,
        )
        db_session.refresh(guest)
        assert guest.created_at.tzinfo is not None
        assert abs((datetime.now(timezone.utc) - guest.created_at).total_seconds()) < 5
        update_guest(db_session, guest, display_name="Updated", is_minor=None)
        db_session.refresh(guest)
        assert guest.display_name == "Updated"
        assert guest.updated_at.tzinfo is not None
        remove_guest(db_session, guest)
