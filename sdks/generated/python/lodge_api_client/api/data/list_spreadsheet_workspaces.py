from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.spreadsheet_workspace_read import SpreadsheetWorkspaceRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    project_id: UUID,
    include_archived: bool | Unset = False,
    source_document_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    params["include_archived"] = include_archived

    json_source_document_id: None | str | Unset
    if isinstance(source_document_id, Unset):
        json_source_document_id = UNSET
    elif isinstance(source_document_id, UUID):
        json_source_document_id = str(source_document_id)
    else:
        json_source_document_id = source_document_id
    params["source_document_id"] = json_source_document_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/spreadsheet-workspaces",
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[SpreadsheetWorkspaceRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = SpreadsheetWorkspaceRead.from_dict(response_200_item_data)

            response_200.append(response_200_item)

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
) -> Response[HTTPValidationError | list[SpreadsheetWorkspaceRead]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_archived: bool | Unset = False,
    source_document_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[SpreadsheetWorkspaceRead]]:
    """List Spreadsheet Workspaces

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        source_document_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[SpreadsheetWorkspaceRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_archived=include_archived,
        source_document_id=source_document_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_archived: bool | Unset = False,
    source_document_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[SpreadsheetWorkspaceRead] | None:
    """List Spreadsheet Workspaces

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        source_document_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[SpreadsheetWorkspaceRead]
    """

    return sync_detailed(
        client=client,
        project_id=project_id,
        include_archived=include_archived,
        source_document_id=source_document_id,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_archived: bool | Unset = False,
    source_document_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[SpreadsheetWorkspaceRead]]:
    """List Spreadsheet Workspaces

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        source_document_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[SpreadsheetWorkspaceRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_archived=include_archived,
        source_document_id=source_document_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_archived: bool | Unset = False,
    source_document_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[SpreadsheetWorkspaceRead] | None:
    """List Spreadsheet Workspaces

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        source_document_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[SpreadsheetWorkspaceRead]
    """

    return (
        await asyncio_detailed(
            client=client,
            project_id=project_id,
            include_archived=include_archived,
            source_document_id=source_document_id,
        )
    ).parsed
