from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.model_asset_read import ModelAssetRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    include_archived: bool | Unset = False,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_branch_id, Unset):
        headers["X-Lodge-Branch-Id"] = x_lodge_branch_id

    params: dict[str, Any] = {}

    params["include_archived"] = include_archived

    params["limit"] = limit

    params["offset"] = offset

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/models".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[ModelAssetRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = ModelAssetRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[ModelAssetRead]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    include_archived: bool | Unset = False,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[ModelAssetRead]]:
    """List Models

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ModelAssetRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    include_archived: bool | Unset = False,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[ModelAssetRead] | None:
    """List Models

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ModelAssetRead]
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
        x_lodge_branch_id=x_lodge_branch_id,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    include_archived: bool | Unset = False,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[ModelAssetRead]]:
    """List Models

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ModelAssetRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    include_archived: bool | Unset = False,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[ModelAssetRead] | None:
    """List Models

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ModelAssetRead]
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            include_archived=include_archived,
            limit=limit,
            offset=offset,
            x_lodge_branch_id=x_lodge_branch_id,
        )
    ).parsed
