from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.upload_session_create import UploadSessionCreate
from ...models.upload_session_read import UploadSessionRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    body: UploadSessionCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_library_folder, Unset):
        headers["X-Lodge-Library-Folder"] = x_lodge_library_folder

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/files/upload/sessions".format(
            project_id=quote(str(project_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | UploadSessionRead | None:
    if response.status_code == 201:
        response_201 = UploadSessionRead.from_dict(response.json())

        return response_201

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
    *,
    client: AuthenticatedClient,
    body: UploadSessionCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[HTTPValidationError | UploadSessionRead]:
    """Create Upload Session

     Open a resumable upload and return the chunk plan to follow.

    Args:
        project_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (UploadSessionCreate): What a client declares before sending the first chunk.

            The string bounds match the session table's columns. A table model
            does not validate its own field lengths, so without them an
            over-long name reaches PostgreSQL and comes back as a 500 rather
            than a refusal the caller can read. The stored name is sanitized
            again at the sink, where the file asset is created.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | UploadSessionRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: UploadSessionCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> HTTPValidationError | UploadSessionRead | None:
    """Create Upload Session

     Open a resumable upload and return the chunk plan to follow.

    Args:
        project_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (UploadSessionCreate): What a client declares before sending the first chunk.

            The string bounds match the session table's columns. A table model
            does not validate its own field lengths, so without them an
            over-long name reaches PostgreSQL and comes back as a 500 rather
            than a refusal the caller can read. The stored name is sanitized
            again at the sink, where the file asset is created.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | UploadSessionRead
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: UploadSessionCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[HTTPValidationError | UploadSessionRead]:
    """Create Upload Session

     Open a resumable upload and return the chunk plan to follow.

    Args:
        project_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (UploadSessionCreate): What a client declares before sending the first chunk.

            The string bounds match the session table's columns. A table model
            does not validate its own field lengths, so without them an
            over-long name reaches PostgreSQL and comes back as a 500 rather
            than a refusal the caller can read. The stored name is sanitized
            again at the sink, where the file asset is created.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | UploadSessionRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: UploadSessionCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> HTTPValidationError | UploadSessionRead | None:
    """Create Upload Session

     Open a resumable upload and return the chunk plan to follow.

    Args:
        project_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (UploadSessionCreate): What a client declares before sending the first chunk.

            The string bounds match the session table's columns. A table model
            does not validate its own field lengths, so without them an
            over-long name reaches PostgreSQL and comes back as a 500 rather
            than a refusal the caller can read. The stored name is sanitized
            again at the sink, where the file asset is created.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | UploadSessionRead
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            body=body,
            x_lodge_library_folder=x_lodge_library_folder,
        )
    ).parsed
