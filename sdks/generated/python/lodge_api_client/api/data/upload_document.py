from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.document_upload_result import DocumentUploadResult
from ...models.http_validation_error import HTTPValidationError
from ...models.upload_document_body import UploadDocumentBody
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    body: UploadDocumentBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_library_folder, Unset):
        headers["X-Lodge-Library-Folder"] = x_lodge_library_folder

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/documents/upload",
    }

    _kwargs["files"] = body.to_multipart()

    headers["Content-Type"] = "multipart/form-data; boundary=+++"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> DocumentUploadResult | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = DocumentUploadResult.from_dict(response.json())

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
) -> Response[DocumentUploadResult | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: UploadDocumentBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[DocumentUploadResult | HTTPValidationError]:
    """Upload Document

     Upload a file and run it through the ingestion pipeline.

    A document an App Workspace app uploads (the host bridge marks it with
    ``X-Lodge-App-Workspace-Id``) is always processed on the worker: an app
    in a loop must not be able to hold API request slots with inline
    partitioning and embedding. The header can only make processing deferred,
    never skip a gate.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (UploadDocumentBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DocumentUploadResult | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: UploadDocumentBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> DocumentUploadResult | HTTPValidationError | None:
    """Upload Document

     Upload a file and run it through the ingestion pipeline.

    A document an App Workspace app uploads (the host bridge marks it with
    ``X-Lodge-App-Workspace-Id``) is always processed on the worker: an app
    in a loop must not be able to hold API request slots with inline
    partitioning and embedding. The header can only make processing deferred,
    never skip a gate.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (UploadDocumentBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DocumentUploadResult | HTTPValidationError
    """

    return sync_detailed(
        client=client,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: UploadDocumentBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[DocumentUploadResult | HTTPValidationError]:
    """Upload Document

     Upload a file and run it through the ingestion pipeline.

    A document an App Workspace app uploads (the host bridge marks it with
    ``X-Lodge-App-Workspace-Id``) is always processed on the worker: an app
    in a loop must not be able to hold API request slots with inline
    partitioning and embedding. The header can only make processing deferred,
    never skip a gate.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (UploadDocumentBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DocumentUploadResult | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: UploadDocumentBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> DocumentUploadResult | HTTPValidationError | None:
    """Upload Document

     Upload a file and run it through the ingestion pipeline.

    A document an App Workspace app uploads (the host bridge marks it with
    ``X-Lodge-App-Workspace-Id``) is always processed on the worker: an app
    in a loop must not be able to hold API request slots with inline
    partitioning and embedding. The header can only make processing deferred,
    never skip a gate.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (UploadDocumentBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DocumentUploadResult | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            x_lodge_library_folder=x_lodge_library_folder,
        )
    ).parsed
