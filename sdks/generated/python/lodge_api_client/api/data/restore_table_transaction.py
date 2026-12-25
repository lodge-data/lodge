from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.data_table_restore_run_read import DataTableRestoreRunRead
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    table_id: UUID,
    transaction_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/tables/{table_id}/transactions/{transaction_id}/restore".format(
            table_id=quote(str(table_id), safe=""),
            transaction_id=quote(str(transaction_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> DataTableRestoreRunRead | HTTPValidationError | None:
    if response.status_code == 202:
        response_202 = DataTableRestoreRunRead.from_dict(response.json())

        return response_202

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[DataTableRestoreRunRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    table_id: UUID,
    transaction_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[DataTableRestoreRunRead | HTTPValidationError]:
    """Enqueue Table Transaction Restore

    Args:
        table_id (UUID):
        transaction_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DataTableRestoreRunRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        transaction_id=transaction_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    table_id: UUID,
    transaction_id: UUID,
    *,
    client: AuthenticatedClient,
) -> DataTableRestoreRunRead | HTTPValidationError | None:
    """Enqueue Table Transaction Restore

    Args:
        table_id (UUID):
        transaction_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DataTableRestoreRunRead | HTTPValidationError
    """

    return sync_detailed(
        table_id=table_id,
        transaction_id=transaction_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    table_id: UUID,
    transaction_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[DataTableRestoreRunRead | HTTPValidationError]:
    """Enqueue Table Transaction Restore

    Args:
        table_id (UUID):
        transaction_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DataTableRestoreRunRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        transaction_id=transaction_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    table_id: UUID,
    transaction_id: UUID,
    *,
    client: AuthenticatedClient,
) -> DataTableRestoreRunRead | HTTPValidationError | None:
    """Enqueue Table Transaction Restore

    Args:
        table_id (UUID):
        transaction_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DataTableRestoreRunRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            table_id=table_id,
            transaction_id=transaction_id,
            client=client,
        )
    ).parsed
