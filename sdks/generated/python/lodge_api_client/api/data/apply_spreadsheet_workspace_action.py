from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.apply_spreadsheet_workspace_action_body import ApplySpreadsheetWorkspaceActionBody
from ...models.http_validation_error import HTTPValidationError
from ...models.spreadsheet_action_applied import SpreadsheetActionApplied
from ...types import Response


def _get_kwargs(
    workspace_id: UUID,
    *,
    body: ApplySpreadsheetWorkspaceActionBody,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/spreadsheet-workspaces/{workspace_id}/actions".format(
            workspace_id=quote(str(workspace_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | SpreadsheetActionApplied | None:
    if response.status_code == 200:
        response_200 = SpreadsheetActionApplied.from_dict(response.json())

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
) -> Response[HTTPValidationError | SpreadsheetActionApplied]:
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
    body: ApplySpreadsheetWorkspaceActionBody,
) -> Response[HTTPValidationError | SpreadsheetActionApplied]:
    """Apply Spreadsheet Workspace Action

     Apply a validated workbook action and fence the realtime Y.Doc.

    This is the human/UI mirror of ``control_spreadsheet_workspace``:
    both surfaces go through ``SpreadsheetWorkbookActionService`` so
    sheet/range validation, cached formula enforcement, chart metadata,
    pivots, and technical indicators cannot diverge.

    Args:
        workspace_id (UUID):
        body (ApplySpreadsheetWorkspaceActionBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SpreadsheetActionApplied]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ApplySpreadsheetWorkspaceActionBody,
) -> HTTPValidationError | SpreadsheetActionApplied | None:
    """Apply Spreadsheet Workspace Action

     Apply a validated workbook action and fence the realtime Y.Doc.

    This is the human/UI mirror of ``control_spreadsheet_workspace``:
    both surfaces go through ``SpreadsheetWorkbookActionService`` so
    sheet/range validation, cached formula enforcement, chart metadata,
    pivots, and technical indicators cannot diverge.

    Args:
        workspace_id (UUID):
        body (ApplySpreadsheetWorkspaceActionBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SpreadsheetActionApplied
    """

    return sync_detailed(
        workspace_id=workspace_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ApplySpreadsheetWorkspaceActionBody,
) -> Response[HTTPValidationError | SpreadsheetActionApplied]:
    """Apply Spreadsheet Workspace Action

     Apply a validated workbook action and fence the realtime Y.Doc.

    This is the human/UI mirror of ``control_spreadsheet_workspace``:
    both surfaces go through ``SpreadsheetWorkbookActionService`` so
    sheet/range validation, cached formula enforcement, chart metadata,
    pivots, and technical indicators cannot diverge.

    Args:
        workspace_id (UUID):
        body (ApplySpreadsheetWorkspaceActionBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SpreadsheetActionApplied]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ApplySpreadsheetWorkspaceActionBody,
) -> HTTPValidationError | SpreadsheetActionApplied | None:
    """Apply Spreadsheet Workspace Action

     Apply a validated workbook action and fence the realtime Y.Doc.

    This is the human/UI mirror of ``control_spreadsheet_workspace``:
    both surfaces go through ``SpreadsheetWorkbookActionService`` so
    sheet/range validation, cached formula enforcement, chart metadata,
    pivots, and technical indicators cannot diverge.

    Args:
        workspace_id (UUID):
        body (ApplySpreadsheetWorkspaceActionBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SpreadsheetActionApplied
    """

    return (
        await asyncio_detailed(
            workspace_id=workspace_id,
            client=client,
            body=body,
        )
    ).parsed
