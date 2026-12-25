from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.data_table_read import DataTableRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    project_id: UUID,
    include_archived: bool | Unset = False,
    q: None | str | Unset = UNSET,
    include_columns: bool | Unset = True,
    include_counts: bool | Unset = False,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    params["include_archived"] = include_archived

    json_q: None | str | Unset
    if isinstance(q, Unset):
        json_q = UNSET
    else:
        json_q = q
    params["q"] = json_q

    params["include_columns"] = include_columns

    params["include_counts"] = include_counts

    params["limit"] = limit

    params["offset"] = offset

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/tables",
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[DataTableRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = DataTableRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[DataTableRead]]:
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
    q: None | str | Unset = UNSET,
    include_columns: bool | Unset = True,
    include_counts: bool | Unset = False,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> Response[HTTPValidationError | list[DataTableRead]]:
    """List Tables

     List all data tables for a project.

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        q (None | str | Unset):
        include_columns (bool | Unset):  Default: True.
        include_counts (bool | Unset):  Default: False.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[DataTableRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_archived=include_archived,
        q=q,
        include_columns=include_columns,
        include_counts=include_counts,
        limit=limit,
        offset=offset,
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
    q: None | str | Unset = UNSET,
    include_columns: bool | Unset = True,
    include_counts: bool | Unset = False,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> HTTPValidationError | list[DataTableRead] | None:
    """List Tables

     List all data tables for a project.

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        q (None | str | Unset):
        include_columns (bool | Unset):  Default: True.
        include_counts (bool | Unset):  Default: False.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[DataTableRead]
    """

    return sync_detailed(
        client=client,
        project_id=project_id,
        include_archived=include_archived,
        q=q,
        include_columns=include_columns,
        include_counts=include_counts,
        limit=limit,
        offset=offset,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_archived: bool | Unset = False,
    q: None | str | Unset = UNSET,
    include_columns: bool | Unset = True,
    include_counts: bool | Unset = False,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> Response[HTTPValidationError | list[DataTableRead]]:
    """List Tables

     List all data tables for a project.

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        q (None | str | Unset):
        include_columns (bool | Unset):  Default: True.
        include_counts (bool | Unset):  Default: False.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[DataTableRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_archived=include_archived,
        q=q,
        include_columns=include_columns,
        include_counts=include_counts,
        limit=limit,
        offset=offset,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_archived: bool | Unset = False,
    q: None | str | Unset = UNSET,
    include_columns: bool | Unset = True,
    include_counts: bool | Unset = False,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> HTTPValidationError | list[DataTableRead] | None:
    """List Tables

     List all data tables for a project.

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        q (None | str | Unset):
        include_columns (bool | Unset):  Default: True.
        include_counts (bool | Unset):  Default: False.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[DataTableRead]
    """

    return (
        await asyncio_detailed(
            client=client,
            project_id=project_id,
            include_archived=include_archived,
            q=q,
            include_columns=include_columns,
            include_counts=include_counts,
            limit=limit,
            offset=offset,
        )
    ).parsed
