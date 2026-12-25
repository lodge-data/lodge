from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.spreadsheet_workspace_create import SpreadsheetWorkspaceCreate
from ...models.spreadsheet_workspace_read import SpreadsheetWorkspaceRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    body: SpreadsheetWorkspaceCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_library_folder, Unset):
        headers["X-Lodge-Library-Folder"] = x_lodge_library_folder

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/spreadsheet-workspaces",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | SpreadsheetWorkspaceRead | None:
    if response.status_code == 201:
        response_201 = SpreadsheetWorkspaceRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | SpreadsheetWorkspaceRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: SpreadsheetWorkspaceCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[HTTPValidationError | SpreadsheetWorkspaceRead]:
    """Create Spreadsheet Workspace

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (SpreadsheetWorkspaceCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SpreadsheetWorkspaceRead]
    """

    kwargs = _get_kwargs(
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: SpreadsheetWorkspaceCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> HTTPValidationError | SpreadsheetWorkspaceRead | None:
    """Create Spreadsheet Workspace

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (SpreadsheetWorkspaceCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SpreadsheetWorkspaceRead
    """

    return sync_detailed(
        client=client,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: SpreadsheetWorkspaceCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[HTTPValidationError | SpreadsheetWorkspaceRead]:
    """Create Spreadsheet Workspace

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (SpreadsheetWorkspaceCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SpreadsheetWorkspaceRead]
    """

    kwargs = _get_kwargs(
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: SpreadsheetWorkspaceCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> HTTPValidationError | SpreadsheetWorkspaceRead | None:
    """Create Spreadsheet Workspace

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (SpreadsheetWorkspaceCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SpreadsheetWorkspaceRead
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            x_lodge_library_folder=x_lodge_library_folder,
        )
    ).parsed
