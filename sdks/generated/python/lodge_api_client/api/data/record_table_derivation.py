from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.table_derivation_create import TableDerivationCreate
from ...models.table_derivation_out import TableDerivationOut
from ...types import Response


def _get_kwargs(
    table_id: UUID,
    *,
    body: TableDerivationCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/tables/{table_id}/derived-from".format(
            table_id=quote(str(table_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TableDerivationOut | None:
    if response.status_code == 201:
        response_201 = TableDerivationOut.from_dict(response.json())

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
) -> Response[HTTPValidationError | TableDerivationOut]:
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
    body: TableDerivationCreate,
) -> Response[HTTPValidationError | TableDerivationOut]:
    """Record Table Derivation

     Record the sources a table was made from and how.

    Each source must be a file, document or table in the table's project that
    the caller may read. Recording the same source again is a no-op, so the
    first method stated for it stands. Sources are recorded on Main: a table's
    origin does not differ between branches.

    Args:
        table_id (UUID):
        body (TableDerivationCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TableDerivationOut]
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
    body: TableDerivationCreate,
) -> HTTPValidationError | TableDerivationOut | None:
    """Record Table Derivation

     Record the sources a table was made from and how.

    Each source must be a file, document or table in the table's project that
    the caller may read. Recording the same source again is a no-op, so the
    first method stated for it stands. Sources are recorded on Main: a table's
    origin does not differ between branches.

    Args:
        table_id (UUID):
        body (TableDerivationCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TableDerivationOut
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
    body: TableDerivationCreate,
) -> Response[HTTPValidationError | TableDerivationOut]:
    """Record Table Derivation

     Record the sources a table was made from and how.

    Each source must be a file, document or table in the table's project that
    the caller may read. Recording the same source again is a no-op, so the
    first method stated for it stands. Sources are recorded on Main: a table's
    origin does not differ between branches.

    Args:
        table_id (UUID):
        body (TableDerivationCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TableDerivationOut]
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
    body: TableDerivationCreate,
) -> HTTPValidationError | TableDerivationOut | None:
    """Record Table Derivation

     Record the sources a table was made from and how.

    Each source must be a file, document or table in the table's project that
    the caller may read. Recording the same source again is a no-op, so the
    first method stated for it stands. Sources are recorded on Main: a table's
    origin does not differ between branches.

    Args:
        table_id (UUID):
        body (TableDerivationCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TableDerivationOut
    """

    return (
        await asyncio_detailed(
            table_id=table_id,
            client=client,
            body=body,
        )
    ).parsed
