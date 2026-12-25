from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.video_asset_read import VideoAssetRead
from ...types import Response


def _get_kwargs(
    project_id: UUID,
    video_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/videos/{video_id}".format(
            project_id=quote(str(project_id), safe=""),
            video_id=quote(str(video_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | VideoAssetRead | None:
    if response.status_code == 200:
        response_200 = VideoAssetRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | VideoAssetRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    video_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | VideoAssetRead]:
    """Get Video

    Args:
        project_id (UUID):
        video_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | VideoAssetRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        video_id=video_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    video_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | VideoAssetRead | None:
    """Get Video

    Args:
        project_id (UUID):
        video_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | VideoAssetRead
    """

    return sync_detailed(
        project_id=project_id,
        video_id=video_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    video_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | VideoAssetRead]:
    """Get Video

    Args:
        project_id (UUID):
        video_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | VideoAssetRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        video_id=video_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    video_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | VideoAssetRead | None:
    """Get Video

    Args:
        project_id (UUID):
        video_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | VideoAssetRead
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            video_id=video_id,
            client=client,
        )
    ).parsed
