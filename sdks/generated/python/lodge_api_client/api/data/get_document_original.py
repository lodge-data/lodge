from http import HTTPStatus
from io import BytesIO
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, File, Response, Unset


def _get_kwargs(
    document_id: UUID,
    *,
    download: bool | Unset = False,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["download"] = download

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/documents/{document_id}/original".format(
            document_id=quote(str(document_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> File | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = File(payload=BytesIO(response.content))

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
) -> Response[File | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    document_id: UUID,
    *,
    client: AuthenticatedClient,
    download: bool | Unset = False,
) -> Response[File | HTTPValidationError]:
    """Get Document Original

     Return the original uploaded/connector file bytes.

    The storage key is read from the authorized Document row only. This keeps
    the original-file path under the same project, consent, export-control, and
    disclosure gates as extracted chunks/elements. The original carries every
    chunk and element, so viewing it requires reading all of them and
    downloading it requires exporting all of them.

    Args:
        document_id (UUID):
        download (bool | Unset): Download the original instead of viewing it. Viewing a safe media
            type needs read access to the document and every chunk and element; downloading, or any
            type that cannot be shown inline, needs export. Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[File | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        document_id=document_id,
        download=download,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    document_id: UUID,
    *,
    client: AuthenticatedClient,
    download: bool | Unset = False,
) -> File | HTTPValidationError | None:
    """Get Document Original

     Return the original uploaded/connector file bytes.

    The storage key is read from the authorized Document row only. This keeps
    the original-file path under the same project, consent, export-control, and
    disclosure gates as extracted chunks/elements. The original carries every
    chunk and element, so viewing it requires reading all of them and
    downloading it requires exporting all of them.

    Args:
        document_id (UUID):
        download (bool | Unset): Download the original instead of viewing it. Viewing a safe media
            type needs read access to the document and every chunk and element; downloading, or any
            type that cannot be shown inline, needs export. Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        File | HTTPValidationError
    """

    return sync_detailed(
        document_id=document_id,
        client=client,
        download=download,
    ).parsed


async def asyncio_detailed(
    document_id: UUID,
    *,
    client: AuthenticatedClient,
    download: bool | Unset = False,
) -> Response[File | HTTPValidationError]:
    """Get Document Original

     Return the original uploaded/connector file bytes.

    The storage key is read from the authorized Document row only. This keeps
    the original-file path under the same project, consent, export-control, and
    disclosure gates as extracted chunks/elements. The original carries every
    chunk and element, so viewing it requires reading all of them and
    downloading it requires exporting all of them.

    Args:
        document_id (UUID):
        download (bool | Unset): Download the original instead of viewing it. Viewing a safe media
            type needs read access to the document and every chunk and element; downloading, or any
            type that cannot be shown inline, needs export. Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[File | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        document_id=document_id,
        download=download,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    document_id: UUID,
    *,
    client: AuthenticatedClient,
    download: bool | Unset = False,
) -> File | HTTPValidationError | None:
    """Get Document Original

     Return the original uploaded/connector file bytes.

    The storage key is read from the authorized Document row only. This keeps
    the original-file path under the same project, consent, export-control, and
    disclosure gates as extracted chunks/elements. The original carries every
    chunk and element, so viewing it requires reading all of them and
    downloading it requires exporting all of them.

    Args:
        document_id (UUID):
        download (bool | Unset): Download the original instead of viewing it. Viewing a safe media
            type needs read access to the document and every chunk and element; downloading, or any
            type that cannot be shown inline, needs export. Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        File | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            document_id=document_id,
            client=client,
            download=download,
        )
    ).parsed
