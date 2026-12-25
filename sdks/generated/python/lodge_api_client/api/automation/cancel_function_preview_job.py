from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.function_preview_status import FunctionPreviewStatus
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    function_id: UUID,
    job_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/functions/{function_id}/dry-run-jobs/{job_id}/cancel".format(
            function_id=quote(str(function_id), safe=""),
            job_id=quote(str(job_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> FunctionPreviewStatus | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = FunctionPreviewStatus.from_dict(response.json())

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
) -> Response[FunctionPreviewStatus | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    function_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[FunctionPreviewStatus | HTTPValidationError]:
    """Cancel Function Preview Job

    Args:
        function_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[FunctionPreviewStatus | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        function_id=function_id,
        job_id=job_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    function_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> FunctionPreviewStatus | HTTPValidationError | None:
    """Cancel Function Preview Job

    Args:
        function_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        FunctionPreviewStatus | HTTPValidationError
    """

    return sync_detailed(
        function_id=function_id,
        job_id=job_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    function_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[FunctionPreviewStatus | HTTPValidationError]:
    """Cancel Function Preview Job

    Args:
        function_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[FunctionPreviewStatus | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        function_id=function_id,
        job_id=job_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    function_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> FunctionPreviewStatus | HTTPValidationError | None:
    """Cancel Function Preview Job

    Args:
        function_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        FunctionPreviewStatus | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            function_id=function_id,
            job_id=job_id,
            client=client,
        )
    ).parsed
