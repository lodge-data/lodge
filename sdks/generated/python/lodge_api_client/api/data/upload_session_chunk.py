from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.upload_session_chunk_files_body import UploadSessionChunkFilesBody
from ...models.upload_session_read import UploadSessionRead
from ...types import UNSET, File, Response, Unset


def _get_kwargs(
    project_id: UUID,
    session_id: UUID,
    chunk_index: int,
    *,
    body: File | UploadSessionChunkFilesBody | Unset = UNSET,
    x_lodge_sha256: str | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_sha256, Unset):
        headers["X-Lodge-SHA256"] = x_lodge_sha256

    _kwargs: dict[str, Any] = {
        "method": "put",
        "url": "/api/projects/{project_id}/files/upload/sessions/{session_id}/chunks/{chunk_index}".format(
            project_id=quote(str(project_id), safe=""),
            session_id=quote(str(session_id), safe=""),
            chunk_index=quote(str(chunk_index), safe=""),
        ),
    }

    if isinstance(body, File):
        _kwargs["content"] = body.payload
        headers["Content-Type"] = "application/octet-stream"
    if isinstance(body, UploadSessionChunkFilesBody):
        _kwargs["files"] = body.to_multipart()

        headers["Content-Type"] = "multipart/form-data; boundary=+++"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | UploadSessionRead | None:
    if response.status_code == 200:
        response_200 = UploadSessionRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | UploadSessionRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    session_id: UUID,
    chunk_index: int,
    *,
    client: AuthenticatedClient,
    body: File | UploadSessionChunkFilesBody | Unset = UNSET,
    x_lodge_sha256: str | Unset = UNSET,
) -> Response[HTTPValidationError | UploadSessionRead]:
    """Upload Session Chunk

     Store one part of an open upload.

    Chunks are strictly sequential, so the staged parts can never contain
    a hole that completion would silently join across. Re-sending a chunk
    the server already has is a no-op rather than an error: an ambiguous
    network failure leaves the client unable to tell whether its last
    request landed, and the safe reaction to that is to send it again.

    Args:
        project_id (UUID):
        session_id (UUID):
        chunk_index (int):
        x_lodge_sha256 (str | Unset):
        body (File):
        body (UploadSessionChunkFilesBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | UploadSessionRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        session_id=session_id,
        chunk_index=chunk_index,
        body=body,
        x_lodge_sha256=x_lodge_sha256,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    session_id: UUID,
    chunk_index: int,
    *,
    client: AuthenticatedClient,
    body: File | UploadSessionChunkFilesBody | Unset = UNSET,
    x_lodge_sha256: str | Unset = UNSET,
) -> HTTPValidationError | UploadSessionRead | None:
    """Upload Session Chunk

     Store one part of an open upload.

    Chunks are strictly sequential, so the staged parts can never contain
    a hole that completion would silently join across. Re-sending a chunk
    the server already has is a no-op rather than an error: an ambiguous
    network failure leaves the client unable to tell whether its last
    request landed, and the safe reaction to that is to send it again.

    Args:
        project_id (UUID):
        session_id (UUID):
        chunk_index (int):
        x_lodge_sha256 (str | Unset):
        body (File):
        body (UploadSessionChunkFilesBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | UploadSessionRead
    """

    return sync_detailed(
        project_id=project_id,
        session_id=session_id,
        chunk_index=chunk_index,
        client=client,
        body=body,
        x_lodge_sha256=x_lodge_sha256,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    session_id: UUID,
    chunk_index: int,
    *,
    client: AuthenticatedClient,
    body: File | UploadSessionChunkFilesBody | Unset = UNSET,
    x_lodge_sha256: str | Unset = UNSET,
) -> Response[HTTPValidationError | UploadSessionRead]:
    """Upload Session Chunk

     Store one part of an open upload.

    Chunks are strictly sequential, so the staged parts can never contain
    a hole that completion would silently join across. Re-sending a chunk
    the server already has is a no-op rather than an error: an ambiguous
    network failure leaves the client unable to tell whether its last
    request landed, and the safe reaction to that is to send it again.

    Args:
        project_id (UUID):
        session_id (UUID):
        chunk_index (int):
        x_lodge_sha256 (str | Unset):
        body (File):
        body (UploadSessionChunkFilesBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | UploadSessionRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        session_id=session_id,
        chunk_index=chunk_index,
        body=body,
        x_lodge_sha256=x_lodge_sha256,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    session_id: UUID,
    chunk_index: int,
    *,
    client: AuthenticatedClient,
    body: File | UploadSessionChunkFilesBody | Unset = UNSET,
    x_lodge_sha256: str | Unset = UNSET,
) -> HTTPValidationError | UploadSessionRead | None:
    """Upload Session Chunk

     Store one part of an open upload.

    Chunks are strictly sequential, so the staged parts can never contain
    a hole that completion would silently join across. Re-sending a chunk
    the server already has is a no-op rather than an error: an ambiguous
    network failure leaves the client unable to tell whether its last
    request landed, and the safe reaction to that is to send it again.

    Args:
        project_id (UUID):
        session_id (UUID):
        chunk_index (int):
        x_lodge_sha256 (str | Unset):
        body (File):
        body (UploadSessionChunkFilesBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | UploadSessionRead
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            session_id=session_id,
            chunk_index=chunk_index,
            client=client,
            body=body,
            x_lodge_sha256=x_lodge_sha256,
        )
    ).parsed
