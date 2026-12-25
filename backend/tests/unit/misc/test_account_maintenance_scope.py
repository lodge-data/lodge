"""The account credential route rejects a foreign tenant before reading sign-in."""

import asyncio
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api.connectors import account_credentials as api
from backend.core.auth.base import AuthUser
from backend.models.connectors.accounts import ConnectorAccount


def test_account_status_rejects_a_foreign_tenant_at_the_route_boundary(monkeypatch):
    user = AuthUser(user_id=str(uuid.uuid4()), email="owner@example.invalid", display_name="Owner")
    account = ConnectorAccount(
        owner_user_id=uuid.UUID(user.user_id),
        tenant_id=uuid.uuid4(),
        connector_type="example",
        display_name="Owned",
        credentials_encrypted="",
    )
    project_id = uuid.uuid4()
    session = SimpleNamespace(
        get=lambda *args: account, exec=lambda *args: SimpleNamespace(first=lambda: None)
    )

    @contextmanager
    def get_session():
        yield session

    monkeypatch.setattr(api, "get_session", get_session)
    monkeypatch.setattr(
        api,
        "verify_project_access",
        lambda *args, **kwargs: SimpleNamespace(tenant_id=uuid.uuid4()),
    )
    monkeypatch.setattr(api, "authorize_credential_edit", lambda *args: None)
    monkeypatch.setattr(
        api,
        "connector_source",
        lambda *args: (
            None,
            SimpleNamespace(auth=None, supports_oauth=False, credentials_schema={}),
        ),
    )
    with pytest.raises(HTTPException) as failure:
        api.account_credentials_status(account.id, project_id, user)
    assert failure.value.status_code == 404


@pytest.mark.parametrize("principal", ["api_key", "service_account", "person"])
def test_account_credential_rotation_requires_a_person_before_lookup(monkeypatch, principal):
    user = AuthUser(
        user_id=str(uuid.uuid4()),
        email="owner@example.invalid",
        display_name="Owner",
        principal_kind="service_account" if principal == "service_account" else "user",
        granted_scopes=["write:connectors"] if principal == "api_key" else None,
    )

    @contextmanager
    def get_session():
        yield object()

    monkeypatch.setattr(api, "get_session", get_session)
    looked_up = []

    def owner_lookup(*args, **kwargs):
        looked_up.append(True)
        raise LookupError("signed-in person reached owner lookup")

    monkeypatch.setattr(api, "verify_project_access", owner_lookup)
    expected = LookupError if principal == "person" else HTTPException
    with pytest.raises(expected) as failure:
        asyncio.run(
            api.rotate_account_credentials(
                uuid.uuid4(),
                uuid.uuid4(),
                api.ConnectorCredentialsRotation(credentials={}),
                request=None,
                user=user,
            )
        )
    if principal == "person":
        assert looked_up == [True]
    else:
        assert looked_up == []
        assert failure.value.status_code == 403
        assert failure.value.detail == "Sign in to manage connected accounts."
