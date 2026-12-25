from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.spreadsheet_materialize_result import SpreadsheetMaterializeResult
from ...models.spreadsheet_workspace_materialize import SpreadsheetWorkspaceMaterialize
from ...types import UNSET, Response, Unset


def _get_kwargs(
    workspace_id: UUID,
    *,
    body: None | SpreadsheetWorkspaceMaterialize | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/spreadsheet-workspaces/{workspace_id}/materialize".format(
            workspace_id=quote(str(workspace_id), safe=""),
        ),
    }

    if not isinstance(body, Unset):
        if isinstance(body, SpreadsheetWorkspaceMaterialize):
            _kwargs["json"] = body.to_dict()
        else:
            _kwargs["json"] = body

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | SpreadsheetMaterializeResult | None:
    if response.status_code == 200:
        response_200 = SpreadsheetMaterializeResult.from_dict(response.json())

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
) -> Response[HTTPValidationError | SpreadsheetMaterializeResult]:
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
    body: None | SpreadsheetWorkspaceMaterialize | Unset = UNSET,
) -> Response[HTTPValidationError | SpreadsheetMaterializeResult]:
    """Materialize Spreadsheet Workspace

     Walk the workbook state, build a DataFrame, and write it
    back to the bound DataTable as a new transaction.

    Reuses ``create_table_from_dataframe`` with ``target_datatable_id``
    so the existing DataTable row gets a new transaction (rather
    than a new row): the registry-driven version-control loop
    (commit ledger, time-travel reads, drift detection) just
    works against this surface as it does for any other write
    path. The legacy connector / manual upload paths land
    transactions the same way.

    Rejection cases:
    - data_source_kind != "datatable" -> 422 (blank and document-
      backed workspaces have nowhere to materialize TO).
    - data_source_id pointing at a missing or cross-project
      DataTable → 404 (defense-in-depth; the create endpoint
      already enforces project match, but ID rebinding via a
      direct PATCH to data_source_id isn't currently exposed
      so this is precautionary).
    - Workbook with too many data rows -> 422.
    - Workbook with no header row / empty cellData -> 422.
    - Bound DataTable has a newer version than the workbook was seeded
      from or last committed as (a newer upload, a restore, another
      writer) -> 409. Committing would replace those rows with the
      workbook's older copy; reseed the workbook from the table first.

    Args:
        workspace_id (UUID):
        body (None | SpreadsheetWorkspaceMaterialize | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SpreadsheetMaterializeResult]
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
    body: None | SpreadsheetWorkspaceMaterialize | Unset = UNSET,
) -> HTTPValidationError | SpreadsheetMaterializeResult | None:
    """Materialize Spreadsheet Workspace

     Walk the workbook state, build a DataFrame, and write it
    back to the bound DataTable as a new transaction.

    Reuses ``create_table_from_dataframe`` with ``target_datatable_id``
    so the existing DataTable row gets a new transaction (rather
    than a new row): the registry-driven version-control loop
    (commit ledger, time-travel reads, drift detection) just
    works against this surface as it does for any other write
    path. The legacy connector / manual upload paths land
    transactions the same way.

    Rejection cases:
    - data_source_kind != "datatable" -> 422 (blank and document-
      backed workspaces have nowhere to materialize TO).
    - data_source_id pointing at a missing or cross-project
      DataTable → 404 (defense-in-depth; the create endpoint
      already enforces project match, but ID rebinding via a
      direct PATCH to data_source_id isn't currently exposed
      so this is precautionary).
    - Workbook with too many data rows -> 422.
    - Workbook with no header row / empty cellData -> 422.
    - Bound DataTable has a newer version than the workbook was seeded
      from or last committed as (a newer upload, a restore, another
      writer) -> 409. Committing would replace those rows with the
      workbook's older copy; reseed the workbook from the table first.

    Args:
        workspace_id (UUID):
        body (None | SpreadsheetWorkspaceMaterialize | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SpreadsheetMaterializeResult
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
    body: None | SpreadsheetWorkspaceMaterialize | Unset = UNSET,
) -> Response[HTTPValidationError | SpreadsheetMaterializeResult]:
    """Materialize Spreadsheet Workspace

     Walk the workbook state, build a DataFrame, and write it
    back to the bound DataTable as a new transaction.

    Reuses ``create_table_from_dataframe`` with ``target_datatable_id``
    so the existing DataTable row gets a new transaction (rather
    than a new row): the registry-driven version-control loop
    (commit ledger, time-travel reads, drift detection) just
    works against this surface as it does for any other write
    path. The legacy connector / manual upload paths land
    transactions the same way.

    Rejection cases:
    - data_source_kind != "datatable" -> 422 (blank and document-
      backed workspaces have nowhere to materialize TO).
    - data_source_id pointing at a missing or cross-project
      DataTable → 404 (defense-in-depth; the create endpoint
      already enforces project match, but ID rebinding via a
      direct PATCH to data_source_id isn't currently exposed
      so this is precautionary).
    - Workbook with too many data rows -> 422.
    - Workbook with no header row / empty cellData -> 422.
    - Bound DataTable has a newer version than the workbook was seeded
      from or last committed as (a newer upload, a restore, another
      writer) -> 409. Committing would replace those rows with the
      workbook's older copy; reseed the workbook from the table first.

    Args:
        workspace_id (UUID):
        body (None | SpreadsheetWorkspaceMaterialize | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SpreadsheetMaterializeResult]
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
    body: None | SpreadsheetWorkspaceMaterialize | Unset = UNSET,
) -> HTTPValidationError | SpreadsheetMaterializeResult | None:
    """Materialize Spreadsheet Workspace

     Walk the workbook state, build a DataFrame, and write it
    back to the bound DataTable as a new transaction.

    Reuses ``create_table_from_dataframe`` with ``target_datatable_id``
    so the existing DataTable row gets a new transaction (rather
    than a new row): the registry-driven version-control loop
    (commit ledger, time-travel reads, drift detection) just
    works against this surface as it does for any other write
    path. The legacy connector / manual upload paths land
    transactions the same way.

    Rejection cases:
    - data_source_kind != "datatable" -> 422 (blank and document-
      backed workspaces have nowhere to materialize TO).
    - data_source_id pointing at a missing or cross-project
      DataTable → 404 (defense-in-depth; the create endpoint
      already enforces project match, but ID rebinding via a
      direct PATCH to data_source_id isn't currently exposed
      so this is precautionary).
    - Workbook with too many data rows -> 422.
    - Workbook with no header row / empty cellData -> 422.
    - Bound DataTable has a newer version than the workbook was seeded
      from or last committed as (a newer upload, a restore, another
      writer) -> 409. Committing would replace those rows with the
      workbook's older copy; reseed the workbook from the table first.

    Args:
        workspace_id (UUID):
        body (None | SpreadsheetWorkspaceMaterialize | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SpreadsheetMaterializeResult
    """

    return (
        await asyncio_detailed(
            workspace_id=workspace_id,
            client=client,
            body=body,
        )
    ).parsed
