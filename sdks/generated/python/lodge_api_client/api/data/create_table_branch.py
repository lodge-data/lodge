from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.data_table_branch_create import DataTableBranchCreate
from ...models.data_table_branch_read import DataTableBranchRead
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    table_id: UUID,
    *,
    body: DataTableBranchCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/tables/{table_id}/branches".format(
            table_id=quote(str(table_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> DataTableBranchRead | HTTPValidationError | None:
    if response.status_code == 201:
        response_201 = DataTableBranchRead.from_dict(response.json())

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
) -> Response[DataTableBranchRead | HTTPValidationError]:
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
    body: DataTableBranchCreate,
) -> Response[DataTableBranchRead | HTTPValidationError]:
    """Create Table Branch

    Args:
        table_id (UUID):
        body (DataTableBranchCreate): POST body for ``/tables/{datatable_id}/branches``.

            ``from_transaction_id`` is optional — when omitted, the new
            branch starts at the current default branch's head, which is
            the most common "branch off main" intent. Specifying a
            transaction id supports historical branches (branch from any
            past commit).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DataTableBranchRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: DataTableBranchCreate,
) -> DataTableBranchRead | HTTPValidationError | None:
    """Create Table Branch

    Args:
        table_id (UUID):
        body (DataTableBranchCreate): POST body for ``/tables/{datatable_id}/branches``.

            ``from_transaction_id`` is optional — when omitted, the new
            branch starts at the current default branch's head, which is
            the most common "branch off main" intent. Specifying a
            transaction id supports historical branches (branch from any
            past commit).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DataTableBranchRead | HTTPValidationError
    """

    return sync_detailed(
        table_id=table_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: DataTableBranchCreate,
) -> Response[DataTableBranchRead | HTTPValidationError]:
    """Create Table Branch

    Args:
        table_id (UUID):
        body (DataTableBranchCreate): POST body for ``/tables/{datatable_id}/branches``.

            ``from_transaction_id`` is optional — when omitted, the new
            branch starts at the current default branch's head, which is
            the most common "branch off main" intent. Specifying a
            transaction id supports historical branches (branch from any
            past commit).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DataTableBranchRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: DataTableBranchCreate,
) -> DataTableBranchRead | HTTPValidationError | None:
    """Create Table Branch

    Args:
        table_id (UUID):
        body (DataTableBranchCreate): POST body for ``/tables/{datatable_id}/branches``.

            ``from_transaction_id`` is optional — when omitted, the new
            branch starts at the current default branch's head, which is
            the most common "branch off main" intent. Specifying a
            transaction id supports historical branches (branch from any
            past commit).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DataTableBranchRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            table_id=table_id,
            client=client,
            body=body,
        )
    ).parsed
