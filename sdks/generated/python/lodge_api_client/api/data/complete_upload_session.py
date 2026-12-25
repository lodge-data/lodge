from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.file_asset_read import FileAssetRead
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    project_id: UUID,
    session_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/files/upload/sessions/{session_id}/complete".format(
            project_id=quote(str(project_id), safe=""),
            session_id=quote(str(session_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> FileAssetRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = FileAssetRead.from_dict(response.json())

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
) -> Response[FileAssetRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    session_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[FileAssetRead | HTTPValidationError]:
    """Complete Upload Session

     Join the staged parts into the File asset the upload was for.

    Completing twice returns the same file rather than building a second
    one: the session records which asset it produced, and a client that
    lost the first response has no other way to find out that it won.

    Deliberately a sync route, so it runs in the threadpool. Completion
    reads every staged part twice (malware scan, then the joined write)
    and waits on the scanner's verdict: minutes for a full-length video.
    As a coroutine, that blocking work would stall every other request on
    the API process's event loop for the whole time.

    Args:
        project_id (UUID):
        session_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[FileAssetRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        session_id=session_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    session_id: UUID,
    *,
    client: AuthenticatedClient,
) -> FileAssetRead | HTTPValidationError | None:
    """Complete Upload Session

     Join the staged parts into the File asset the upload was for.

    Completing twice returns the same file rather than building a second
    one: the session records which asset it produced, and a client that
    lost the first response has no other way to find out that it won.

    Deliberately a sync route, so it runs in the threadpool. Completion
    reads every staged part twice (malware scan, then the joined write)
    and waits on the scanner's verdict: minutes for a full-length video.
    As a coroutine, that blocking work would stall every other request on
    the API process's event loop for the whole time.

    Args:
        project_id (UUID):
        session_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        FileAssetRead | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        session_id=session_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    session_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[FileAssetRead | HTTPValidationError]:
    """Complete Upload Session

     Join the staged parts into the File asset the upload was for.

    Completing twice returns the same file rather than building a second
    one: the session records which asset it produced, and a client that
    lost the first response has no other way to find out that it won.

    Deliberately a sync route, so it runs in the threadpool. Completion
    reads every staged part twice (malware scan, then the joined write)
    and waits on the scanner's verdict: minutes for a full-length video.
    As a coroutine, that blocking work would stall every other request on
    the API process's event loop for the whole time.

    Args:
        project_id (UUID):
        session_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[FileAssetRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        session_id=session_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    session_id: UUID,
    *,
    client: AuthenticatedClient,
) -> FileAssetRead | HTTPValidationError | None:
    """Complete Upload Session

     Join the staged parts into the File asset the upload was for.

    Completing twice returns the same file rather than building a second
    one: the session records which asset it produced, and a client that
    lost the first response has no other way to find out that it won.

    Deliberately a sync route, so it runs in the threadpool. Completion
    reads every staged part twice (malware scan, then the joined write)
    and waits on the scanner's verdict: minutes for a full-length video.
    As a coroutine, that blocking work would stall every other request on
    the API process's event loop for the whole time.

    Args:
        project_id (UUID):
        session_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        FileAssetRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            session_id=session_id,
            client=client,
        )
    ).parsed
