from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.connector_pipeline_create import ConnectorPipelineCreate
from ...models.connector_pipeline_use import ConnectorPipelineUse
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    connector_id: UUID,
    *,
    body: ConnectorPipelineCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_library_folder, Unset):
        headers["X-Lodge-Library-Folder"] = x_lodge_library_folder

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/connectors/{connector_id}/pipelines".format(
            connector_id=quote(str(connector_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> ConnectorPipelineUse | HTTPValidationError | None:
    if response.status_code == 201:
        response_201 = ConnectorPipelineUse.from_dict(response.json())

        return response_201

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[ConnectorPipelineUse | HTTPValidationError]:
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
    body: ConnectorPipelineCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[ConnectorPipelineUse | HTTPValidationError]:
    """Create Connector Pipeline

     Create a pipeline that brings this connection's data in, where the caller chose.

    It holds the connection's sync step and the start that reads what the
    connection receives. Nothing creates one without a person asking.

    Args:
        connector_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (ConnectorPipelineCreate): Name for the new pipeline; its Library folder comes from
            the creation header.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ConnectorPipelineUse | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        connector_id=connector_id,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ConnectorPipelineCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> ConnectorPipelineUse | HTTPValidationError | None:
    """Create Connector Pipeline

     Create a pipeline that brings this connection's data in, where the caller chose.

    It holds the connection's sync step and the start that reads what the
    connection receives. Nothing creates one without a person asking.

    Args:
        connector_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (ConnectorPipelineCreate): Name for the new pipeline; its Library folder comes from
            the creation header.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ConnectorPipelineUse | HTTPValidationError
    """

    return sync_detailed(
        connector_id=connector_id,
        client=client,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    ).parsed


async def asyncio_detailed(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ConnectorPipelineCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[ConnectorPipelineUse | HTTPValidationError]:
    """Create Connector Pipeline

     Create a pipeline that brings this connection's data in, where the caller chose.

    It holds the connection's sync step and the start that reads what the
    connection receives. Nothing creates one without a person asking.

    Args:
        connector_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (ConnectorPipelineCreate): Name for the new pipeline; its Library folder comes from
            the creation header.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ConnectorPipelineUse | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        connector_id=connector_id,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ConnectorPipelineCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> ConnectorPipelineUse | HTTPValidationError | None:
    """Create Connector Pipeline

     Create a pipeline that brings this connection's data in, where the caller chose.

    It holds the connection's sync step and the start that reads what the
    connection receives. Nothing creates one without a person asking.

    Args:
        connector_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (ConnectorPipelineCreate): Name for the new pipeline; its Library folder comes from
            the creation header.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ConnectorPipelineUse | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            connector_id=connector_id,
            client=client,
            body=body,
            x_lodge_library_folder=x_lodge_library_folder,
        )
    ).parsed
