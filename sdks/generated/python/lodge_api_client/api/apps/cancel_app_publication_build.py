from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.app_build_read import AppBuildRead
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    workspace_id: UUID,
    job_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/app-workspaces/{workspace_id}/publication/builds/{job_id}/cancel".format(
            workspace_id=quote(str(workspace_id), safe=""),
            job_id=quote(str(job_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AppBuildRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = AppBuildRead.from_dict(response.json())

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
) -> Response[AppBuildRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    workspace_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[AppBuildRead | HTTPValidationError]:
    """Cancel App Publication Build

     Cancel a queued or running build and stop its compiler process.

    Args:
        workspace_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppBuildRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
        job_id=job_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    workspace_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> AppBuildRead | HTTPValidationError | None:
    """Cancel App Publication Build

     Cancel a queued or running build and stop its compiler process.

    Args:
        workspace_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppBuildRead | HTTPValidationError
    """

    return sync_detailed(
        workspace_id=workspace_id,
        job_id=job_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    workspace_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[AppBuildRead | HTTPValidationError]:
    """Cancel App Publication Build

     Cancel a queued or running build and stop its compiler process.

    Args:
        workspace_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppBuildRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
        job_id=job_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    workspace_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> AppBuildRead | HTTPValidationError | None:
    """Cancel App Publication Build

     Cancel a queued or running build and stop its compiler process.

    Args:
        workspace_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppBuildRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            workspace_id=workspace_id,
            job_id=job_id,
            client=client,
        )
    ).parsed
