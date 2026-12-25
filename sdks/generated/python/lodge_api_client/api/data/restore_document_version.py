from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.document_read import DocumentRead
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    document_id: UUID,
    version_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/documents/{document_id}/versions/{version_id}/restore".format(
            document_id=quote(str(document_id), safe=""),
            version_id=quote(str(version_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> DocumentRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = DocumentRead.from_dict(response.json())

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
) -> Response[DocumentRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    document_id: UUID,
    version_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[DocumentRead | HTTPValidationError]:
    """Restore Document Version

     Admin-only: restore the document's metadata from a past snapshot.

    Args:
        document_id (UUID):
        version_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DocumentRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        document_id=document_id,
        version_id=version_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    document_id: UUID,
    version_id: UUID,
    *,
    client: AuthenticatedClient,
) -> DocumentRead | HTTPValidationError | None:
    """Restore Document Version

     Admin-only: restore the document's metadata from a past snapshot.

    Args:
        document_id (UUID):
        version_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DocumentRead | HTTPValidationError
    """

    return sync_detailed(
        document_id=document_id,
        version_id=version_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    document_id: UUID,
    version_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[DocumentRead | HTTPValidationError]:
    """Restore Document Version

     Admin-only: restore the document's metadata from a past snapshot.

    Args:
        document_id (UUID):
        version_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DocumentRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        document_id=document_id,
        version_id=version_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    document_id: UUID,
    version_id: UUID,
    *,
    client: AuthenticatedClient,
) -> DocumentRead | HTTPValidationError | None:
    """Restore Document Version

     Admin-only: restore the document's metadata from a past snapshot.

    Args:
        document_id (UUID):
        version_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DocumentRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            document_id=document_id,
            version_id=version_id,
            client=client,
        )
    ).parsed
