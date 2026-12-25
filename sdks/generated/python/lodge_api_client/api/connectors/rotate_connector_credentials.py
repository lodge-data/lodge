from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.connector_credentials_rotation import ConnectorCredentialsRotation
from ...models.connector_credentials_rotation_read import ConnectorCredentialsRotationRead
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    connector_id: UUID,
    *,
    body: ConnectorCredentialsRotation,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/connectors/{connector_id}/credentials".format(
            connector_id=quote(str(connector_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> ConnectorCredentialsRotationRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = ConnectorCredentialsRotationRead.from_dict(response.json())

        return response_200

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[ConnectorCredentialsRotationRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ConnectorCredentialsRotation,
) -> Response[ConnectorCredentialsRotationRead | HTTPValidationError]:
    """Rotate Connector Credentials

     Rotate the encrypted credentials of an existing connector, then test it.

    Lives on its own endpoint (rather than reusing PATCH) so the
    credential surface is explicit: PATCH never touches the encrypted
    blob, this is the only path that does. OAuth-gated sources reject
    here — they re-authorize via the existing OAuth handshake.

    The new credentials are validated against the source's
    `credentials_schema` (same jsonschema-plus-strict-keys pattern as
    the config_json PATCH validator) and against what the selected
    sign-in scheme requires, encrypted with the symmetric key from
    settings, and written to `credentials_encrypted` in a single commit.
    `auth_settings` changes the non-secret half of sign-in (a header
    name, a username) in the same commit, so switching schemes never
    leaves a connection with settings that do not match its secrets.

    The connection is then tested once with what was saved, and its
    status records the result: a pass returns an errored connection to
    service, a rejected key marks it as needing attention. An audit
    event is recorded on a fresh session afterwards so a rollback in
    record_event() can't detach the credential write.

    Args:
        connector_id (UUID):
        body (ConnectorCredentialsRotation): Request body for `POST
            /api/connectors/{id}/credentials`.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ConnectorCredentialsRotationRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        connector_id=connector_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ConnectorCredentialsRotation,
) -> ConnectorCredentialsRotationRead | HTTPValidationError | None:
    """Rotate Connector Credentials

     Rotate the encrypted credentials of an existing connector, then test it.

    Lives on its own endpoint (rather than reusing PATCH) so the
    credential surface is explicit: PATCH never touches the encrypted
    blob, this is the only path that does. OAuth-gated sources reject
    here — they re-authorize via the existing OAuth handshake.

    The new credentials are validated against the source's
    `credentials_schema` (same jsonschema-plus-strict-keys pattern as
    the config_json PATCH validator) and against what the selected
    sign-in scheme requires, encrypted with the symmetric key from
    settings, and written to `credentials_encrypted` in a single commit.
    `auth_settings` changes the non-secret half of sign-in (a header
    name, a username) in the same commit, so switching schemes never
    leaves a connection with settings that do not match its secrets.

    The connection is then tested once with what was saved, and its
    status records the result: a pass returns an errored connection to
    service, a rejected key marks it as needing attention. An audit
    event is recorded on a fresh session afterwards so a rollback in
    record_event() can't detach the credential write.

    Args:
        connector_id (UUID):
        body (ConnectorCredentialsRotation): Request body for `POST
            /api/connectors/{id}/credentials`.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ConnectorCredentialsRotationRead | HTTPValidationError
    """

    return sync_detailed(
        connector_id=connector_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ConnectorCredentialsRotation,
) -> Response[ConnectorCredentialsRotationRead | HTTPValidationError]:
    """Rotate Connector Credentials

     Rotate the encrypted credentials of an existing connector, then test it.

    Lives on its own endpoint (rather than reusing PATCH) so the
    credential surface is explicit: PATCH never touches the encrypted
    blob, this is the only path that does. OAuth-gated sources reject
    here — they re-authorize via the existing OAuth handshake.

    The new credentials are validated against the source's
    `credentials_schema` (same jsonschema-plus-strict-keys pattern as
    the config_json PATCH validator) and against what the selected
    sign-in scheme requires, encrypted with the symmetric key from
    settings, and written to `credentials_encrypted` in a single commit.
    `auth_settings` changes the non-secret half of sign-in (a header
    name, a username) in the same commit, so switching schemes never
    leaves a connection with settings that do not match its secrets.

    The connection is then tested once with what was saved, and its
    status records the result: a pass returns an errored connection to
    service, a rejected key marks it as needing attention. An audit
    event is recorded on a fresh session afterwards so a rollback in
    record_event() can't detach the credential write.

    Args:
        connector_id (UUID):
        body (ConnectorCredentialsRotation): Request body for `POST
            /api/connectors/{id}/credentials`.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ConnectorCredentialsRotationRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        connector_id=connector_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ConnectorCredentialsRotation,
) -> ConnectorCredentialsRotationRead | HTTPValidationError | None:
    """Rotate Connector Credentials

     Rotate the encrypted credentials of an existing connector, then test it.

    Lives on its own endpoint (rather than reusing PATCH) so the
    credential surface is explicit: PATCH never touches the encrypted
    blob, this is the only path that does. OAuth-gated sources reject
    here — they re-authorize via the existing OAuth handshake.

    The new credentials are validated against the source's
    `credentials_schema` (same jsonschema-plus-strict-keys pattern as
    the config_json PATCH validator) and against what the selected
    sign-in scheme requires, encrypted with the symmetric key from
    settings, and written to `credentials_encrypted` in a single commit.
    `auth_settings` changes the non-secret half of sign-in (a header
    name, a username) in the same commit, so switching schemes never
    leaves a connection with settings that do not match its secrets.

    The connection is then tested once with what was saved, and its
    status records the result: a pass returns an errored connection to
    service, a rejected key marks it as needing attention. An audit
    event is recorded on a fresh session afterwards so a rollback in
    record_event() can't detach the credential write.

    Args:
        connector_id (UUID):
        body (ConnectorCredentialsRotation): Request body for `POST
            /api/connectors/{id}/credentials`.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ConnectorCredentialsRotationRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            connector_id=connector_id,
            client=client,
            body=body,
        )
    ).parsed
