from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.connector_config_read import ConnectorConfigRead
from ...models.connector_update import ConnectorUpdate
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    connector_id: UUID,
    *,
    body: ConnectorUpdate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/connectors/{connector_id}".format(
            connector_id=quote(str(connector_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> ConnectorConfigRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = ConnectorConfigRead.from_dict(response.json())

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
) -> Response[ConnectorConfigRead | HTTPValidationError]:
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
    body: ConnectorUpdate,
) -> Response[ConnectorConfigRead | HTTPValidationError]:
    """Update Connector

     Update a connection's display name or config_json.

    Admins bypass project ownership via verify_project_access.

    Args:
        connector_id (UUID):
        body (ConnectorUpdate): A connection's name and settings. When it runs is decided by
            pipelines.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ConnectorConfigRead | HTTPValidationError]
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
    body: ConnectorUpdate,
) -> ConnectorConfigRead | HTTPValidationError | None:
    """Update Connector

     Update a connection's display name or config_json.

    Admins bypass project ownership via verify_project_access.

    Args:
        connector_id (UUID):
        body (ConnectorUpdate): A connection's name and settings. When it runs is decided by
            pipelines.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ConnectorConfigRead | HTTPValidationError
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
    body: ConnectorUpdate,
) -> Response[ConnectorConfigRead | HTTPValidationError]:
    """Update Connector

     Update a connection's display name or config_json.

    Admins bypass project ownership via verify_project_access.

    Args:
        connector_id (UUID):
        body (ConnectorUpdate): A connection's name and settings. When it runs is decided by
            pipelines.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ConnectorConfigRead | HTTPValidationError]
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
    body: ConnectorUpdate,
) -> ConnectorConfigRead | HTTPValidationError | None:
    """Update Connector

     Update a connection's display name or config_json.

    Admins bypass project ownership via verify_project_access.

    Args:
        connector_id (UUID):
        body (ConnectorUpdate): A connection's name and settings. When it runs is decided by
            pipelines.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ConnectorConfigRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            connector_id=connector_id,
            client=client,
            body=body,
        )
    ).parsed
