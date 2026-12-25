from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.file_asset_read import FileAssetRead
from ...models.http_validation_error import HTTPValidationError
from ...models.upload_file_asset_body import UploadFileAssetBody
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    body: UploadFileAssetBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_library_folder, Unset):
        headers["X-Lodge-Library-Folder"] = x_lodge_library_folder

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/files/upload".format(
            project_id=quote(str(project_id), safe=""),
        ),
    }

    _kwargs["files"] = body.to_multipart()

    headers["Content-Type"] = "multipart/form-data; boundary=+++"

    _kwargs["headers"] = headers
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
    *,
    client: AuthenticatedClient,
    body: UploadFileAssetBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[FileAssetRead | HTTPValidationError]:
    """Upload File Asset

     Store arbitrary project attachment bytes as a generic File asset.

    Args:
        project_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (UploadFileAssetBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[FileAssetRead | HTTPValidationError]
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
    body: UploadFileAssetBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> FileAssetRead | HTTPValidationError | None:
    """Upload File Asset

     Store arbitrary project attachment bytes as a generic File asset.

    Args:
        project_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (UploadFileAssetBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        FileAssetRead | HTTPValidationError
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
    body: UploadFileAssetBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[FileAssetRead | HTTPValidationError]:
    """Upload File Asset

     Store arbitrary project attachment bytes as a generic File asset.

    Args:
        project_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (UploadFileAssetBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[FileAssetRead | HTTPValidationError]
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
    body: UploadFileAssetBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> FileAssetRead | HTTPValidationError | None:
    """Upload File Asset

     Store arbitrary project attachment bytes as a generic File asset.

    Args:
        project_id (UUID):
        x_lodge_library_folder (UUID | Unset):
        body (UploadFileAssetBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        FileAssetRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            body=body,
            x_lodge_library_folder=x_lodge_library_folder,
        )
    ).parsed
