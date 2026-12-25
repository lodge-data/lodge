from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.table_preview import TablePreview
from ...types import UNSET, Response, Unset


def _get_kwargs(
    table_id: UUID,
    *,
    project_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 20,
    offset: int | Unset = 0,
    branch: None | Unset | UUID = UNSET,
    as_of_transaction: None | Unset | UUID = UNSET,
    locator: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    elif isinstance(project_id, UUID):
        json_project_id = str(project_id)
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params["limit"] = limit

    params["offset"] = offset

    json_branch: None | str | Unset
    if isinstance(branch, Unset):
        json_branch = UNSET
    elif isinstance(branch, UUID):
        json_branch = str(branch)
    else:
        json_branch = branch
    params["branch"] = json_branch

    json_as_of_transaction: None | str | Unset
    if isinstance(as_of_transaction, Unset):
        json_as_of_transaction = UNSET
    elif isinstance(as_of_transaction, UUID):
        json_as_of_transaction = str(as_of_transaction)
    else:
        json_as_of_transaction = as_of_transaction
    params["as_of_transaction"] = json_as_of_transaction

    json_locator: None | str | Unset
    if isinstance(locator, Unset):
        json_locator = UNSET
    else:
        json_locator = locator
    params["locator"] = json_locator

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/tables/{table_id}/preview".format(
            table_id=quote(str(table_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TablePreview | None:
    if response.status_code == 200:
        response_200 = TablePreview.from_dict(response.json())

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
) -> Response[HTTPValidationError | TablePreview]:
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
    project_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 20,
    offset: int | Unset = 0,
    branch: None | Unset | UUID = UNSET,
    as_of_transaction: None | Unset | UUID = UNSET,
    locator: None | str | Unset = UNSET,
) -> Response[HTTPValidationError | TablePreview]:
    """Preview Table

     Preview rows from a data table.

    Args:
        table_id (UUID):
        project_id (None | Unset | UUID):
        limit (int | Unset):  Default: 20.
        offset (int | Unset):  Default: 0.
        branch (None | Unset | UUID):
        as_of_transaction (None | Unset | UUID):
        locator (None | str | Unset): Optional JSON datatable locator used to return focused
            preview rows.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TablePreview]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        project_id=project_id,
        limit=limit,
        offset=offset,
        branch=branch,
        as_of_transaction=as_of_transaction,
        locator=locator,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 20,
    offset: int | Unset = 0,
    branch: None | Unset | UUID = UNSET,
    as_of_transaction: None | Unset | UUID = UNSET,
    locator: None | str | Unset = UNSET,
) -> HTTPValidationError | TablePreview | None:
    """Preview Table

     Preview rows from a data table.

    Args:
        table_id (UUID):
        project_id (None | Unset | UUID):
        limit (int | Unset):  Default: 20.
        offset (int | Unset):  Default: 0.
        branch (None | Unset | UUID):
        as_of_transaction (None | Unset | UUID):
        locator (None | str | Unset): Optional JSON datatable locator used to return focused
            preview rows.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TablePreview
    """

    return sync_detailed(
        table_id=table_id,
        client=client,
        project_id=project_id,
        limit=limit,
        offset=offset,
        branch=branch,
        as_of_transaction=as_of_transaction,
        locator=locator,
    ).parsed


async def asyncio_detailed(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 20,
    offset: int | Unset = 0,
    branch: None | Unset | UUID = UNSET,
    as_of_transaction: None | Unset | UUID = UNSET,
    locator: None | str | Unset = UNSET,
) -> Response[HTTPValidationError | TablePreview]:
    """Preview Table

     Preview rows from a data table.

    Args:
        table_id (UUID):
        project_id (None | Unset | UUID):
        limit (int | Unset):  Default: 20.
        offset (int | Unset):  Default: 0.
        branch (None | Unset | UUID):
        as_of_transaction (None | Unset | UUID):
        locator (None | str | Unset): Optional JSON datatable locator used to return focused
            preview rows.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TablePreview]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        project_id=project_id,
        limit=limit,
        offset=offset,
        branch=branch,
        as_of_transaction=as_of_transaction,
        locator=locator,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 20,
    offset: int | Unset = 0,
    branch: None | Unset | UUID = UNSET,
    as_of_transaction: None | Unset | UUID = UNSET,
    locator: None | str | Unset = UNSET,
) -> HTTPValidationError | TablePreview | None:
    """Preview Table

     Preview rows from a data table.

    Args:
        table_id (UUID):
        project_id (None | Unset | UUID):
        limit (int | Unset):  Default: 20.
        offset (int | Unset):  Default: 0.
        branch (None | Unset | UUID):
        as_of_transaction (None | Unset | UUID):
        locator (None | str | Unset): Optional JSON datatable locator used to return focused
            preview rows.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TablePreview
    """

    return (
        await asyncio_detailed(
            table_id=table_id,
            client=client,
            project_id=project_id,
            limit=limit,
            offset=offset,
            branch=branch,
            as_of_transaction=as_of_transaction,
            locator=locator,
        )
    ).parsed
