from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.spreadsheet_workspace_read import SpreadsheetWorkspaceRead
from ...types import Response


def _get_kwargs(
    workspace_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/spreadsheet-workspaces/{workspace_id}/reseed".format(
            workspace_id=quote(str(workspace_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | SpreadsheetWorkspaceRead | None:
    if response.status_code == 200:
        response_200 = SpreadsheetWorkspaceRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | SpreadsheetWorkspaceRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | SpreadsheetWorkspaceRead]:
    """Reseed Spreadsheet Workspace

     Re-run the bound-DataTable seed and overwrite ``state_json``.

    Use cases:

    1. The original create-time seed silently fell through to
       header-only because the source blob was briefly unreachable
       (pre-fix that path was logged-and-swallowed; post-fix it 502s,
       but already-broken workspaces stay broken until reseeded).
    2. The source DataTable gained or lost rows since the workspace
       was created and the operator wants the workbook synced. A table
       with a newer version than the workbook (a newer upload, a
       restore) refuses materialize with 409 until the workbook is
       reseeded; reseeding records that version as the one the
       workbook now holds.

    Destructive on user edits — overwrites whatever is in
    ``state_json`` today. Frontend warns before calling. Returns 502
    when the seed itself fails (object storage / parquet IO), so
    the user sees a real error instead of a header-only "success".

    Args:
        workspace_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SpreadsheetWorkspaceRead]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | SpreadsheetWorkspaceRead | None:
    """Reseed Spreadsheet Workspace

     Re-run the bound-DataTable seed and overwrite ``state_json``.

    Use cases:

    1. The original create-time seed silently fell through to
       header-only because the source blob was briefly unreachable
       (pre-fix that path was logged-and-swallowed; post-fix it 502s,
       but already-broken workspaces stay broken until reseeded).
    2. The source DataTable gained or lost rows since the workspace
       was created and the operator wants the workbook synced. A table
       with a newer version than the workbook (a newer upload, a
       restore) refuses materialize with 409 until the workbook is
       reseeded; reseeding records that version as the one the
       workbook now holds.

    Destructive on user edits — overwrites whatever is in
    ``state_json`` today. Frontend warns before calling. Returns 502
    when the seed itself fails (object storage / parquet IO), so
    the user sees a real error instead of a header-only "success".

    Args:
        workspace_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SpreadsheetWorkspaceRead
    """

    return sync_detailed(
        workspace_id=workspace_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | SpreadsheetWorkspaceRead]:
    """Reseed Spreadsheet Workspace

     Re-run the bound-DataTable seed and overwrite ``state_json``.

    Use cases:

    1. The original create-time seed silently fell through to
       header-only because the source blob was briefly unreachable
       (pre-fix that path was logged-and-swallowed; post-fix it 502s,
       but already-broken workspaces stay broken until reseeded).
    2. The source DataTable gained or lost rows since the workspace
       was created and the operator wants the workbook synced. A table
       with a newer version than the workbook (a newer upload, a
       restore) refuses materialize with 409 until the workbook is
       reseeded; reseeding records that version as the one the
       workbook now holds.

    Destructive on user edits — overwrites whatever is in
    ``state_json`` today. Frontend warns before calling. Returns 502
    when the seed itself fails (object storage / parquet IO), so
    the user sees a real error instead of a header-only "success".

    Args:
        workspace_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SpreadsheetWorkspaceRead]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | SpreadsheetWorkspaceRead | None:
    """Reseed Spreadsheet Workspace

     Re-run the bound-DataTable seed and overwrite ``state_json``.

    Use cases:

    1. The original create-time seed silently fell through to
       header-only because the source blob was briefly unreachable
       (pre-fix that path was logged-and-swallowed; post-fix it 502s,
       but already-broken workspaces stay broken until reseeded).
    2. The source DataTable gained or lost rows since the workspace
       was created and the operator wants the workbook synced. A table
       with a newer version than the workbook (a newer upload, a
       restore) refuses materialize with 409 until the workbook is
       reseeded; reseeding records that version as the one the
       workbook now holds.

    Destructive on user edits — overwrites whatever is in
    ``state_json`` today. Frontend warns before calling. Returns 502
    when the seed itself fails (object storage / parquet IO), so
    the user sees a real error instead of a header-only "success".

    Args:
        workspace_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SpreadsheetWorkspaceRead
    """

    return (
        await asyncio_detailed(
            workspace_id=workspace_id,
            client=client,
        )
    ).parsed
