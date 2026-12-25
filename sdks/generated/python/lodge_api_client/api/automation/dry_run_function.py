from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.function_dry_run import FunctionDryRun
from ...models.function_dry_run_request import FunctionDryRunRequest
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    function_id: UUID,
    *,
    body: FunctionDryRunRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/functions/{function_id}/dry-run".format(
            function_id=quote(str(function_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> FunctionDryRun | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = FunctionDryRun.from_dict(response.json())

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
) -> Response[FunctionDryRun | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    function_id: UUID,
    *,
    client: AuthenticatedClient,
    body: FunctionDryRunRequest,
) -> Response[FunctionDryRun | HTTPValidationError]:
    """Dry Run Function

     Run generated function source without creating runs, lineage, or assets.

    Args:
        function_id (UUID):
        body (FunctionDryRunRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[FunctionDryRun | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        function_id=function_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    function_id: UUID,
    *,
    client: AuthenticatedClient,
    body: FunctionDryRunRequest,
) -> FunctionDryRun | HTTPValidationError | None:
    """Dry Run Function

     Run generated function source without creating runs, lineage, or assets.

    Args:
        function_id (UUID):
        body (FunctionDryRunRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        FunctionDryRun | HTTPValidationError
    """

    return sync_detailed(
        function_id=function_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    function_id: UUID,
    *,
    client: AuthenticatedClient,
    body: FunctionDryRunRequest,
) -> Response[FunctionDryRun | HTTPValidationError]:
    """Dry Run Function

     Run generated function source without creating runs, lineage, or assets.

    Args:
        function_id (UUID):
        body (FunctionDryRunRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[FunctionDryRun | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        function_id=function_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    function_id: UUID,
    *,
    client: AuthenticatedClient,
    body: FunctionDryRunRequest,
) -> FunctionDryRun | HTTPValidationError | None:
    """Dry Run Function

     Run generated function source without creating runs, lineage, or assets.

    Args:
        function_id (UUID):
        body (FunctionDryRunRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        FunctionDryRun | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            function_id=function_id,
            client=client,
            body=body,
        )
    ).parsed
