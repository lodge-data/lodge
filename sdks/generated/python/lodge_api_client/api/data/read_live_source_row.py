from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.live_row_request import LiveRowRequest
from ...models.live_source_row import LiveSourceRow
from ...types import UNSET, Response, Unset


def _get_kwargs(
    table_id: UUID,
    *,
    body: LiveRowRequest,
    project_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    params: dict[str, Any] = {}

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    elif isinstance(project_id, UUID):
        json_project_id = str(project_id)
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/tables/{table_id}/live-source-row".format(
            table_id=quote(str(table_id), safe=""),
        ),
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | LiveSourceRow | None:
    if response.status_code == 200:
        response_200 = LiveSourceRow.from_dict(response.json())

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
) -> Response[HTTPValidationError | LiveSourceRow]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: LiveRowRequest,
    project_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | LiveSourceRow]:
    """Read Live Source Row

     Read only an authorized, schema-matched registered source table.

    Args:
        table_id (UUID):
        project_id (None | Unset | UUID):
        body (LiveRowRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | LiveSourceRow]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        body=body,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: LiveRowRequest,
    project_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | LiveSourceRow | None:
    """Read Live Source Row

     Read only an authorized, schema-matched registered source table.

    Args:
        table_id (UUID):
        project_id (None | Unset | UUID):
        body (LiveRowRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | LiveSourceRow
    """

    return sync_detailed(
        table_id=table_id,
        client=client,
        body=body,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: LiveRowRequest,
    project_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | LiveSourceRow]:
    """Read Live Source Row

     Read only an authorized, schema-matched registered source table.

    Args:
        table_id (UUID):
        project_id (None | Unset | UUID):
        body (LiveRowRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | LiveSourceRow]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        body=body,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: LiveRowRequest,
    project_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | LiveSourceRow | None:
    """Read Live Source Row

     Read only an authorized, schema-matched registered source table.

    Args:
        table_id (UUID):
        project_id (None | Unset | UUID):
        body (LiveRowRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | LiveSourceRow
    """

    return (
        await asyncio_detailed(
            table_id=table_id,
            client=client,
            body=body,
            project_id=project_id,
        )
    ).parsed
