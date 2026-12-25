from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.upload_session_read import UploadSessionRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    limit: int | Unset = 20,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["limit"] = limit

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/files/upload/sessions".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[UploadSessionRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = UploadSessionRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[UploadSessionRead]]:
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
    limit: int | Unset = 20,
) -> Response[HTTPValidationError | list[UploadSessionRead]]:
    """List Upload Sessions

     The caller's own uploads in this branch that are not finished, cancelled or expired.

    A browser that reloads mid-upload keeps the bytes it sent on the server but loses
    the session id. Listing only the caller's sessions, newest first, lets it offer to
    resume when the same file is chosen again; nobody else's uploads are visible.

    Args:
        project_id (UUID):
        limit (int | Unset):  Default: 20.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[UploadSessionRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        limit=limit,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 20,
) -> HTTPValidationError | list[UploadSessionRead] | None:
    """List Upload Sessions

     The caller's own uploads in this branch that are not finished, cancelled or expired.

    A browser that reloads mid-upload keeps the bytes it sent on the server but loses
    the session id. Listing only the caller's sessions, newest first, lets it offer to
    resume when the same file is chosen again; nobody else's uploads are visible.

    Args:
        project_id (UUID):
        limit (int | Unset):  Default: 20.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[UploadSessionRead]
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        limit=limit,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 20,
) -> Response[HTTPValidationError | list[UploadSessionRead]]:
    """List Upload Sessions

     The caller's own uploads in this branch that are not finished, cancelled or expired.

    A browser that reloads mid-upload keeps the bytes it sent on the server but loses
    the session id. Listing only the caller's sessions, newest first, lets it offer to
    resume when the same file is chosen again; nobody else's uploads are visible.

    Args:
        project_id (UUID):
        limit (int | Unset):  Default: 20.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[UploadSessionRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        limit=limit,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 20,
) -> HTTPValidationError | list[UploadSessionRead] | None:
    """List Upload Sessions

     The caller's own uploads in this branch that are not finished, cancelled or expired.

    A browser that reloads mid-upload keeps the bytes it sent on the server but loses
    the session id. Listing only the caller's sessions, newest first, lets it offer to
    resume when the same file is chosen again; nobody else's uploads are visible.

    Args:
        project_id (UUID):
        limit (int | Unset):  Default: 20.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[UploadSessionRead]
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            limit=limit,
        )
    ).parsed
