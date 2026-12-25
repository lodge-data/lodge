from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.file_promotion_result import FilePromotionResult
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    file_id: UUID,
    *,
    defer_processing: bool | Unset = False,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["defer_processing"] = defer_processing

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/files/{file_id}/promote".format(
            project_id=quote(str(project_id), safe=""),
            file_id=quote(str(file_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> FilePromotionResult | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = FilePromotionResult.from_dict(response.json())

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
) -> Response[FilePromotionResult | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    file_id: UUID,
    *,
    client: AuthenticatedClient,
    defer_processing: bool | Unset = False,
) -> Response[FilePromotionResult | HTTPValidationError]:
    """Promote File Asset

     Promote a stored file into its semantic asset kind.

    Synchronous by default. Interactive user sessions may set
    ``defer_processing=true`` for documents to receive ``status=pending``
    and a durable ``job_id`` before extraction and indexing finish.

    Args:
        project_id (UUID):
        file_id (UUID):
        defer_processing (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[FilePromotionResult | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        file_id=file_id,
        defer_processing=defer_processing,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    file_id: UUID,
    *,
    client: AuthenticatedClient,
    defer_processing: bool | Unset = False,
) -> FilePromotionResult | HTTPValidationError | None:
    """Promote File Asset

     Promote a stored file into its semantic asset kind.

    Synchronous by default. Interactive user sessions may set
    ``defer_processing=true`` for documents to receive ``status=pending``
    and a durable ``job_id`` before extraction and indexing finish.

    Args:
        project_id (UUID):
        file_id (UUID):
        defer_processing (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        FilePromotionResult | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        file_id=file_id,
        client=client,
        defer_processing=defer_processing,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    file_id: UUID,
    *,
    client: AuthenticatedClient,
    defer_processing: bool | Unset = False,
) -> Response[FilePromotionResult | HTTPValidationError]:
    """Promote File Asset

     Promote a stored file into its semantic asset kind.

    Synchronous by default. Interactive user sessions may set
    ``defer_processing=true`` for documents to receive ``status=pending``
    and a durable ``job_id`` before extraction and indexing finish.

    Args:
        project_id (UUID):
        file_id (UUID):
        defer_processing (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[FilePromotionResult | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        file_id=file_id,
        defer_processing=defer_processing,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    file_id: UUID,
    *,
    client: AuthenticatedClient,
    defer_processing: bool | Unset = False,
) -> FilePromotionResult | HTTPValidationError | None:
    """Promote File Asset

     Promote a stored file into its semantic asset kind.

    Synchronous by default. Interactive user sessions may set
    ``defer_processing=true`` for documents to receive ``status=pending``
    and a durable ``job_id`` before extraction and indexing finish.

    Args:
        project_id (UUID):
        file_id (UUID):
        defer_processing (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        FilePromotionResult | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            file_id=file_id,
            client=client,
            defer_processing=defer_processing,
        )
    ).parsed
