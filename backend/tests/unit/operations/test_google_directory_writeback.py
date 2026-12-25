"""Google Workspace staff accounts written back from Lodge: checked, then patched."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from backend.api.connectors.oauth_access import provider_for_access
from backend.api.connectors.oauth_account_state import DIRECTORY_UPDATE, requested_upgrade
from backend.core.connectors.oauth.google import (
    DIRECTORY_ALIAS_SCOPE,
    DIRECTORY_USER_SCOPE,
    GOOGLE_DIRECTORY_OAUTH,
)
from backend.core.connectors.providers import google_directory_writeback as module
from backend.core.connectors.providers.google_directory_writeback import (
    GoogleDirectoryWriter,
    user_version,
)
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.core.connectors.writers.connection import WriteConnection
from backend.modules.ontology.source_writeback.address_directory import (
    GoogleDirectoryAddresser,
)
from backend.modules.ontology.source_writeback.addressing import CellWrite, Unaddressable

USER = {
    "id": "1001",
    "primaryEmail": "tovin@example.org",
    "name": {"givenName": "Tovin", "familyName": "Harrel", "fullName": "Tovin Harrel"},
    "orgUnitPath": "/Staff",
    "suspended": False,
}


class _Google:
    """Admin SDK users: answers GET with the account, PATCH with the patched account."""

    def __init__(self, user: dict[str, Any] | None) -> None:
        self.user = user
        self.calls: list[tuple[str, str, Any]] = []

    def client(self, **_kwargs: Any) -> Any:
        google = self

        class Client:
            def __enter__(self) -> Client:
                return self

            def __exit__(self, *_exc: Any) -> None:
                return None

            def request(self, method: str, url: str, *, headers: Any, json: Any) -> Any:
                google.calls.append((method, url, json))
                if google.user is None:
                    return httpx.Response(404, json={"error": {"message": "Not found"}})
                if method == "PATCH":
                    name = {**google.user["name"], **json.get("name", {})}
                    google.user = {**google.user, **json, "name": name}
                return httpx.Response(200, json=google.user)

        return Client()


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> _Google:
    fake = _Google(json.loads(json.dumps(USER)))
    monkeypatch.setattr(module.httpx, "Client", fake.client)
    monkeypatch.setattr(
        module,
        "write_connection",
        lambda *_args: WriteConnection(
            config={}, secrets={"access_token": "token"}, account_linked=True
        ),
    )
    return fake


def _context() -> WriteContext:
    return WriteContext(
        session_factory=lambda: None,  # type: ignore[arg-type,return-value]
        connector_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=None,
        actor_id=None,
        background=False,
    )


def _update(**fields: Any) -> dict[str, Any]:
    return {"userKey": "1001", "version": user_version(USER), **fields}


def _write(record: dict[str, Any]) -> dict[str, Any]:
    writer = GoogleDirectoryWriter()
    writer.validate("User", "update", record)
    return writer.write(
        _context(), record_type="User", operation="update", record=record, request_id="r1"
    )


def test_a_name_change_resends_the_other_name_part_as_google_holds_it(google: _Google) -> None:
    result = _write(_update(givenName="Tovina"))

    assert result == {"id": "1001", "primaryEmail": "tovin@example.org"}
    assert [call[0] for call in google.calls] == ["GET", "PATCH"]
    assert google.calls[1][2] == {"name": {"givenName": "Tovina", "familyName": "Harrel"}}


def test_org_unit_and_suspension_are_patched_alone(google: _Google) -> None:
    _write(_update(orgUnitPath="/Alumni", suspended=True))

    assert google.calls[1][2] == {"orgUnitPath": "/Alumni", "suspended": True}


def test_an_account_changed_since_lodge_read_it_is_refused_with_its_current_values(
    google: _Google,
) -> None:
    assert google.user is not None
    google.user["orgUnitPath"] = "/Coaches"

    with pytest.raises(ConnectorWriteError) as refused:
        _write(_update(orgUnitPath="/Alumni"))

    assert refused.value.status_code == 409
    assert refused.value.response == {
        "current_version": user_version(google.user),
        "current_values": {"orgUnitPath": "/Coaches"},
    }
    assert [call[0] for call in google.calls] == ["GET"]


def test_a_deleted_account_is_reported_gone(google: _Google) -> None:
    google.user = None

    with pytest.raises(ConnectorWriteError) as refused:
        _write(_update(givenName="Tovina"))

    assert refused.value.response == {"gone": True}


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"givenName": ""}, "givenName must be a name"),
        ({"orgUnitPath": "Staff"}, "organizational unit path"),
        ({"suspended": "yes"}, "suspended must be true or false"),
        ({"primaryEmail": "x@example.org"}, "sets only"),
        ({}, "at least one staff field"),
    ],
)
def test_invalid_staff_updates_are_refused_before_google_is_called(
    google: _Google, fields: dict[str, Any], message: str
) -> None:
    with pytest.raises(ConnectorWriteError, match=message):
        _write(_update(**fields))
    assert google.calls == []


def _cell(column: str, value: Any, source: dict[str, Any] | None = USER) -> CellWrite:
    table = SimpleNamespace(
        id=uuid.uuid4(),
        display_name="Google Workspace users",
        source_path="google_directory:users",
        connector_config_id=uuid.uuid4(),
    )
    row = {"source_json": json.dumps(source) if source is not None else None}
    cell = SimpleNamespace(table=table, row=row, row_id="1001", column=column)
    return CellWrite(cell=cell, value=value, check=True)  # type: ignore[arg-type]


def test_the_addresser_writes_staff_columns_as_google_fields_with_the_read_version() -> None:
    org, suspended = _cell("org_unit", "/Alumni"), _cell("suspended", "true")
    org.cell.table = suspended.cell.table  # type: ignore[misc]

    call = GoogleDirectoryAddresser().address(None, [org, suspended])

    assert (call.record_type, call.operation, call.target_key) == ("User", "update", "User:1001")
    assert call.record == _update(orgUnitPath="/Alumni", suspended=True)
    assert call.fields == {"org_unit": "orgUnitPath", "suspended": "suspended"}


@pytest.mark.parametrize(
    ("column", "value", "message"),
    [
        ("email", "new@example.org", "Lodge writes only first name"),
        ("full_name", "Sam S", "Lodge writes only first name"),
        ("family_name", "", "cannot be cleared"),
        ("org_unit", "Alumni", "a path such as"),
        ("suspended", "maybe", "true or false"),
    ],
)
def test_the_addresser_refuses_what_google_cannot_take(
    column: str, value: Any, message: str
) -> None:
    with pytest.raises(Unaddressable, match=message):
        GoogleDirectoryAddresser().address(None, [_cell(column, value)])


def test_the_addresser_needs_the_account_the_sync_kept() -> None:
    with pytest.raises(Unaddressable, match="did not keep the complete Google account"):
        GoogleDirectoryAddresser().address(None, [_cell("given_name", "Sam", source=None)])


def test_each_directory_change_asks_google_only_for_its_own_scope() -> None:
    def scopes(actions: list[str]) -> set[str]:
        return set(provider_for_access(GOOGLE_DIRECTORY_OAUTH, actions).scopes)

    assert DIRECTORY_USER_SCOPE not in scopes(["read"])
    assert DIRECTORY_ALIAS_SCOPE not in scopes(["read"])
    staff = scopes(["read", DIRECTORY_UPDATE])
    assert DIRECTORY_USER_SCOPE in staff and DIRECTORY_ALIAS_SCOPE not in staff


def test_staff_editing_is_an_upgrade_of_an_existing_directory_login() -> None:
    account = uuid.uuid4()
    assert (
        requested_upgrade(
            "google_directory",
            account,
            enable_gmail_send=False,
            enable_sheets_update=False,
            enable_directory_update=True,
        )
        == DIRECTORY_UPDATE
    )
    with pytest.raises(Exception, match="Google Workspace directory connection"):
        requested_upgrade(
            "google_drive",
            account,
            enable_gmail_send=False,
            enable_sheets_update=False,
            enable_directory_update=True,
        )
    with pytest.raises(Exception, match="Select one login"):
        requested_upgrade(
            "google_directory",
            account,
            enable_gmail_send=False,
            enable_sheets_update=True,
            enable_directory_update=True,
        )
