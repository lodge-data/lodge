from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.video_asset_read import VideoAssetRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    include_archived: bool | Unset = False,
    limit: int | None | Unset = UNSET,
    owned_in_folder: None | Unset | UUID = UNSET,
    in_folder: None | Unset | UUID = UNSET,
    after: None | Unset | UUID = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["include_archived"] = include_archived

    json_limit: int | None | Unset
    if isinstance(limit, Unset):
        json_limit = UNSET
    else:
        json_limit = limit
    params["limit"] = json_limit

    json_owned_in_folder: None | str | Unset
    if isinstance(owned_in_folder, Unset):
        json_owned_in_folder = UNSET
    elif isinstance(owned_in_folder, UUID):
        json_owned_in_folder = str(owned_in_folder)
    else:
        json_owned_in_folder = owned_in_folder
    params["owned_in_folder"] = json_owned_in_folder

    json_in_folder: None | str | Unset
    if isinstance(in_folder, Unset):
        json_in_folder = UNSET
    elif isinstance(in_folder, UUID):
        json_in_folder = str(in_folder)
    else:
        json_in_folder = in_folder
    params["in_folder"] = json_in_folder

    json_after: None | str | Unset
    if isinstance(after, Unset):
        json_after = UNSET
    elif isinstance(after, UUID):
        json_after = str(after)
    else:
        json_after = after
    params["after"] = json_after

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/videos".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[VideoAssetRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = VideoAssetRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[VideoAssetRead]]:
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
    limit: int | None | Unset = UNSET,
    owned_in_folder: None | Unset | UUID = UNSET,
    in_folder: None | Unset | UUID = UNSET,
    after: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[VideoAssetRead]]:
    """List Videos

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        limit (int | None | Unset):
        owned_in_folder (None | Unset | UUID):
        in_folder (None | Unset | UUID):
        after (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[VideoAssetRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_archived=include_archived,
        limit=limit,
        owned_in_folder=owned_in_folder,
        in_folder=in_folder,
        after=after,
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
    limit: int | None | Unset = UNSET,
    owned_in_folder: None | Unset | UUID = UNSET,
    in_folder: None | Unset | UUID = UNSET,
    after: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[VideoAssetRead] | None:
    """List Videos

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        limit (int | None | Unset):
        owned_in_folder (None | Unset | UUID):
        in_folder (None | Unset | UUID):
        after (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[VideoAssetRead]
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        include_archived=include_archived,
        limit=limit,
        owned_in_folder=owned_in_folder,
        in_folder=in_folder,
        after=after,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    include_archived: bool | Unset = False,
    limit: int | None | Unset = UNSET,
    owned_in_folder: None | Unset | UUID = UNSET,
    in_folder: None | Unset | UUID = UNSET,
    after: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[VideoAssetRead]]:
    """List Videos

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        limit (int | None | Unset):
        owned_in_folder (None | Unset | UUID):
        in_folder (None | Unset | UUID):
        after (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[VideoAssetRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_archived=include_archived,
        limit=limit,
        owned_in_folder=owned_in_folder,
        in_folder=in_folder,
        after=after,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    include_archived: bool | Unset = False,
    limit: int | None | Unset = UNSET,
    owned_in_folder: None | Unset | UUID = UNSET,
    in_folder: None | Unset | UUID = UNSET,
    after: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[VideoAssetRead] | None:
    """List Videos

    Args:
        project_id (UUID):
        include_archived (bool | Unset):  Default: False.
        limit (int | None | Unset):
        owned_in_folder (None | Unset | UUID):
        in_folder (None | Unset | UUID):
        after (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[VideoAssetRead]
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            include_archived=include_archived,
            limit=limit,
            owned_in_folder=owned_in_folder,
            in_folder=in_folder,
            after=after,
        )
    ).parsed
