from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.document_read import DocumentRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    project_id: None | Unset | UUID = UNSET,
    offset: int | Unset = 0,
    limit: int | Unset = 50,
    include_deleted: bool | Unset = False,
    deleted_only: bool | Unset = False,
    include_archived: bool | Unset = False,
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

    params["offset"] = offset

    params["limit"] = limit

    params["include_deleted"] = include_deleted

    params["deleted_only"] = deleted_only

    params["include_archived"] = include_archived

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/documents",
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[DocumentRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = DocumentRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[DocumentRead]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    offset: int | Unset = 0,
    limit: int | Unset = 50,
    include_deleted: bool | Unset = False,
    deleted_only: bool | Unset = False,
    include_archived: bool | Unset = False,
) -> Response[HTTPValidationError | list[DocumentRead]]:
    """List Documents

     List documents for the current user.

    By default excludes soft-deleted and archived documents. Pass
    `include_deleted=true` to include soft-deleted rows alongside active ones,
    `deleted_only=true` to see only the trash, and `include_archived=true` to
    include archived rows in either listing.

    Args:
        project_id (None | Unset | UUID):
        offset (int | Unset):  Default: 0.
        limit (int | Unset):  Default: 50.
        include_deleted (bool | Unset):  Default: False.
        deleted_only (bool | Unset):  Default: False.
        include_archived (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[DocumentRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        offset=offset,
        limit=limit,
        include_deleted=include_deleted,
        deleted_only=deleted_only,
        include_archived=include_archived,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    offset: int | Unset = 0,
    limit: int | Unset = 50,
    include_deleted: bool | Unset = False,
    deleted_only: bool | Unset = False,
    include_archived: bool | Unset = False,
) -> HTTPValidationError | list[DocumentRead] | None:
    """List Documents

     List documents for the current user.

    By default excludes soft-deleted and archived documents. Pass
    `include_deleted=true` to include soft-deleted rows alongside active ones,
    `deleted_only=true` to see only the trash, and `include_archived=true` to
    include archived rows in either listing.

    Args:
        project_id (None | Unset | UUID):
        offset (int | Unset):  Default: 0.
        limit (int | Unset):  Default: 50.
        include_deleted (bool | Unset):  Default: False.
        deleted_only (bool | Unset):  Default: False.
        include_archived (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[DocumentRead]
    """

    return sync_detailed(
        client=client,
        project_id=project_id,
        offset=offset,
        limit=limit,
        include_deleted=include_deleted,
        deleted_only=deleted_only,
        include_archived=include_archived,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    offset: int | Unset = 0,
    limit: int | Unset = 50,
    include_deleted: bool | Unset = False,
    deleted_only: bool | Unset = False,
    include_archived: bool | Unset = False,
) -> Response[HTTPValidationError | list[DocumentRead]]:
    """List Documents

     List documents for the current user.

    By default excludes soft-deleted and archived documents. Pass
    `include_deleted=true` to include soft-deleted rows alongside active ones,
    `deleted_only=true` to see only the trash, and `include_archived=true` to
    include archived rows in either listing.

    Args:
        project_id (None | Unset | UUID):
        offset (int | Unset):  Default: 0.
        limit (int | Unset):  Default: 50.
        include_deleted (bool | Unset):  Default: False.
        deleted_only (bool | Unset):  Default: False.
        include_archived (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[DocumentRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        offset=offset,
        limit=limit,
        include_deleted=include_deleted,
        deleted_only=deleted_only,
        include_archived=include_archived,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    offset: int | Unset = 0,
    limit: int | Unset = 50,
    include_deleted: bool | Unset = False,
    deleted_only: bool | Unset = False,
    include_archived: bool | Unset = False,
) -> HTTPValidationError | list[DocumentRead] | None:
    """List Documents

     List documents for the current user.

    By default excludes soft-deleted and archived documents. Pass
    `include_deleted=true` to include soft-deleted rows alongside active ones,
    `deleted_only=true` to see only the trash, and `include_archived=true` to
    include archived rows in either listing.

    Args:
        project_id (None | Unset | UUID):
        offset (int | Unset):  Default: 0.
        limit (int | Unset):  Default: 50.
        include_deleted (bool | Unset):  Default: False.
        deleted_only (bool | Unset):  Default: False.
        include_archived (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[DocumentRead]
    """

    return (
        await asyncio_detailed(
            client=client,
            project_id=project_id,
            offset=offset,
            limit=limit,
            include_deleted=include_deleted,
            deleted_only=deleted_only,
            include_archived=include_archived,
        )
    ).parsed
