from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.data_table_read import DataTableRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    table_id: UUID,
    *,
    columns_limit: int | None | Unset = UNSET,
    include_maintenance: bool | Unset = True,
    include_counts: bool | Unset = False,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_columns_limit: int | None | Unset
    if isinstance(columns_limit, Unset):
        json_columns_limit = UNSET
    else:
        json_columns_limit = columns_limit
    params["columns_limit"] = json_columns_limit

    params["include_maintenance"] = include_maintenance

    params["include_counts"] = include_counts

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/tables/{table_id}".format(
            table_id=quote(str(table_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> DataTableRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = DataTableRead.from_dict(response.json())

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
) -> Response[DataTableRead | HTTPValidationError]:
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
    columns_limit: int | None | Unset = UNSET,
    include_maintenance: bool | Unset = True,
    include_counts: bool | Unset = False,
) -> Response[DataTableRead | HTTPValidationError]:
    """Get Table

     Return metadata for one data table. Project access enforced.

    Args:
        table_id (UUID):
        columns_limit (int | None | Unset):
        include_maintenance (bool | Unset):  Default: True.
        include_counts (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DataTableRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        columns_limit=columns_limit,
        include_maintenance=include_maintenance,
        include_counts=include_counts,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    columns_limit: int | None | Unset = UNSET,
    include_maintenance: bool | Unset = True,
    include_counts: bool | Unset = False,
) -> DataTableRead | HTTPValidationError | None:
    """Get Table

     Return metadata for one data table. Project access enforced.

    Args:
        table_id (UUID):
        columns_limit (int | None | Unset):
        include_maintenance (bool | Unset):  Default: True.
        include_counts (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DataTableRead | HTTPValidationError
    """

    return sync_detailed(
        table_id=table_id,
        client=client,
        columns_limit=columns_limit,
        include_maintenance=include_maintenance,
        include_counts=include_counts,
    ).parsed


async def asyncio_detailed(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    columns_limit: int | None | Unset = UNSET,
    include_maintenance: bool | Unset = True,
    include_counts: bool | Unset = False,
) -> Response[DataTableRead | HTTPValidationError]:
    """Get Table

     Return metadata for one data table. Project access enforced.

    Args:
        table_id (UUID):
        columns_limit (int | None | Unset):
        include_maintenance (bool | Unset):  Default: True.
        include_counts (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DataTableRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        columns_limit=columns_limit,
        include_maintenance=include_maintenance,
        include_counts=include_counts,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    columns_limit: int | None | Unset = UNSET,
    include_maintenance: bool | Unset = True,
    include_counts: bool | Unset = False,
) -> DataTableRead | HTTPValidationError | None:
    """Get Table

     Return metadata for one data table. Project access enforced.

    Args:
        table_id (UUID):
        columns_limit (int | None | Unset):
        include_maintenance (bool | Unset):  Default: True.
        include_counts (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DataTableRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            table_id=table_id,
            client=client,
            columns_limit=columns_limit,
            include_maintenance=include_maintenance,
            include_counts=include_counts,
        )
    ).parsed
