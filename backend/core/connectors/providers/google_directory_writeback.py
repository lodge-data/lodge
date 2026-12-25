"""Google Workspace directory changes: mailbox aliases and staff account fields.

Alias create adds a mailbox alias to a staff account. User update changes the
staff fields Google lets an administrator set as one value: given name, family
name, organizational unit and whether the account is suspended.

Google keeps no version Lodge can send back with an update, so an update is
checked against the account as Lodge last read it: the record's ``version``
is a digest of the four editable fields as synced. The writer reads the
account just before patching it; when any of the four moved, it refuses with
the account's current version and the current value of each field it was
setting, so source write-back can tell an account edited elsewhere (retry)
from a conflicting edit of the same field.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import httpx

from backend.core.connectors.oauth.flow import access_token_from_credentials
from backend.core.connectors.oauth.google import (
    DIRECTORY_ALIAS_SCOPE,
    DIRECTORY_USER_SCOPE,
    GOOGLE_DIRECTORY_OAUTH,
)
from backend.core.connectors.providers.collaboration_writeback import ReviewedCreate, required
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteField,
    WriteRecordType,
    record_digest,
    register_writer,
    write_action,
)
from backend.core.connectors.writers.connection import WriteConnection, write_connection
from backend.core.connectors.writers.http import ProviderResponse, provider_error

API = "https://admin.googleapis.com/admin/directory/v1/users/"
USER_ID = re.compile(r"[0-9]{1,40}\Z")
#: The staff fields an update may set, as Google names them.
USER_FIELDS = ("givenName", "familyName", "orgUnitPath", "suspended")
#: Google's limit on each name part.
NAME_LIMIT = 60


def current_fields(user: dict[str, Any]) -> dict[str, Any]:
    """The editable fields of a directory user record, as Google returns it."""
    raw_name = user.get("name")
    name: dict[str, Any] = raw_name if isinstance(raw_name, dict) else {}
    return {
        "givenName": name.get("givenName"),
        "familyName": name.get("familyName"),
        "orgUnitPath": user.get("orgUnitPath"),
        "suspended": bool(user.get("suspended", False)),
    }


def user_version(user: dict[str, Any]) -> str:
    """The version an update is checked against: the editable fields' digest."""
    return record_digest(current_fields(user))


def _token(conn: WriteConnection) -> str:
    token = (
        conn.secrets.get("access_token")
        if conn.account_linked
        else access_token_from_credentials(GOOGLE_DIRECTORY_OAUTH, conn.secrets)
    )
    if not isinstance(token, str) or not token:
        raise ConnectorWriteError("Reconnect the Google administrator account.")
    return token


def _request(method: str, user_id: str, token: str, *, body: Any = None, before_send=None) -> Any:
    if before_send is not None:
        before_send()
    try:
        with httpx.Client(timeout=30.0, follow_redirects=False) as client:
            response = client.request(
                method,
                API + quote(user_id, safe=""),
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                json=body,
            )
    except httpx.RequestError as exc:
        raise ConnectorWriteError(
            "Google did not confirm the request; check the account in Google Admin before "
            "retrying.",
            provider_details={"definitely_not_sent": method == "GET"},
        ) from exc
    try:
        payload = response.json() if response.content else None
    except ValueError:
        payload = None
    result = ProviderResponse(response.status_code, response.headers, payload, response.text)
    if response.status_code == 404:
        raise ConnectorWriteError(
            "This staff account no longer exists in Google Workspace, so nothing was written.",
            status_code=409,
            response={"gone": True},
            provider_details={"definitely_not_sent": True},
        )
    if not 200 <= response.status_code < 300:
        raise provider_error(
            "Google Workspace directory",
            result,
            f"Google returned HTTP {response.status_code}.",
            references={
                "definitely_not_sent": method == "GET"
                or (400 <= response.status_code < 500 and response.status_code != 408)
            },
        )
    if not isinstance(payload, dict) or not payload.get("id"):
        raise ConnectorWriteError(
            "Google accepted the request but returned an unexpected response; check the "
            "account in Google Admin before retrying."
        )
    return payload


def _validate_update(record: dict[str, Any]) -> dict[str, Any]:
    """The fields to set, after checking the record names one account and its version."""
    allowed = {"userKey", "version", *USER_FIELDS}
    if set(record) - allowed:
        raise ConnectorWriteError(
            "A staff update sets only givenName, familyName, orgUnitPath and suspended."
        )
    if not isinstance(record.get("userKey"), str) or not USER_ID.fullmatch(record["userKey"]):
        raise ConnectorWriteError("Provide the numeric Google user ID.")
    if not isinstance(record.get("version"), str) or not record["version"]:
        raise ConnectorWriteError("Provide the account version Lodge read.")
    values = {name: record[name] for name in USER_FIELDS if name in record}
    if not values:
        raise ConnectorWriteError("An update must change at least one staff field.")
    for name in ("givenName", "familyName"):
        value = values.get(name)
        if name in values and (
            not isinstance(value, str) or not value.strip() or len(value) > NAME_LIMIT
        ):
            raise ConnectorWriteError(
                f"{name} must be a name of 1 to {NAME_LIMIT} characters; Google requires it."
            )
    if "orgUnitPath" in values and (
        not isinstance(values["orgUnitPath"], str) or not values["orgUnitPath"].startswith("/")
    ):
        raise ConnectorWriteError(
            "orgUnitPath must be an organizational unit path such as / or /Staff."
        )
    if "suspended" in values and not isinstance(values["suspended"], bool):
        raise ConnectorWriteError("suspended must be true or false.")
    return values


class GoogleDirectoryWriter(ReviewedCreate):
    connector_type = "google_directory"
    record_types = (
        WriteRecordType(
            "Alias",
            ("create",),
            ("id", "alias", "primaryEmail"),
            fields=(
                required("user_id", "Directory user ID."),
                required("alias", "New email alias."),
            ),
            oauth_scopes=(DIRECTORY_ALIAS_SCOPE,),
            reconnect_reason="Sign in to authorize mailbox alias creation.",
        ),
        WriteRecordType(
            "User",
            ("update",),
            ("id", "primaryEmail"),
            label="Staff account",
            action_labels=(("update", "Change staff names, units and suspension"),),
            fields=(
                WriteField("userKey", "Directory user ID.", required_for=("update",)),
                WriteField("version", "Account version as reviewed.", required_for=("update",)),
                WriteField("givenName", "First name."),
                WriteField("familyName", "Last name."),
                WriteField("orgUnitPath", "Organizational unit path, such as /Staff."),
                WriteField("suspended", "true to suspend the account, false to restore it."),
            ),
            oauth_scopes=(DIRECTORY_USER_SCOPE,),
            reconnect_reason="Sign in to let Lodge change staff accounts.",
        ),
    )

    def _connection_for(self, context: WriteContext, record_type: str) -> WriteConnection:
        kind = next(item for item in self.record_types if item.name == record_type)
        action = write_action(self.connector_type, kind.name, kind.operations[0])
        return write_connection(context, self.connector_type, action)

    def validate(self, record_type, operation, record):
        if record_type == "User":
            if operation != "update":
                raise ConnectorWriteError("Lodge only updates existing staff accounts.")
            _validate_update(record)
            return
        super().validate(record_type, operation, record)

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        if record_type == "User":
            # Keyed by the account version and the change, so the next reviewed
            # change of the same account is a new write.
            return f"{target_key}:{record_digest(record)}"
        return request_key

    def request(self, conn, record):
        user = record["user_id"]
        if not USER_ID.fullmatch(user) or not re.fullmatch(r"[^\s@]+@[^\s@]+", record["alias"]):
            raise ConnectorWriteError("Provide the numeric Google user ID and a valid email alias.")
        return (
            API + user + "/aliases",
            {"Authorization": "Bearer " + _token(conn)},
            {"alias": record["alias"]},
        )

    def write(self, context, *, record_type, operation, record, request_id):
        if record_type != "User":
            return super().write(
                context,
                record_type=record_type,
                operation=operation,
                record=record,
                request_id=request_id,
            )
        values = _validate_update(record)
        token = _token(self._connection_for(context, "User"))
        user_id = record["userKey"]
        user = _request("GET", user_id, token)
        now = current_fields(user)
        if user_version(user) != record["version"]:
            raise ConnectorWriteError(
                "This staff account changed in Google Workspace after Lodge read it.",
                status_code=409,
                response={
                    "current_version": user_version(user),
                    "current_values": {name: now[name] for name in values},
                },
                provider_details={"definitely_not_sent": True},
            )
        body: dict[str, Any] = {}
        if "givenName" in values or "familyName" in values:
            # Google replaces the name as a whole: the part not edited is resent as it is.
            body["name"] = {
                "givenName": values.get("givenName", now["givenName"]),
                "familyName": values.get("familyName", now["familyName"]),
            }
        for name in ("orgUnitPath", "suspended"):
            if name in values:
                body[name] = values[name]
        patched = _request("PATCH", user_id, token, body=body, before_send=context.before_write)
        return {"id": patched["id"], "primaryEmail": patched.get("primaryEmail")}


register_writer(GoogleDirectoryWriter())

__all__ = ["USER_FIELDS", "GoogleDirectoryWriter", "current_fields", "user_version"]
