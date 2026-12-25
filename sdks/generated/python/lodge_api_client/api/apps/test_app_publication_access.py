from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.public_app_access_test import PublicAppAccessTest
from ...models.public_app_access_test_result import PublicAppAccessTestResult
from ...types import Response


def _get_kwargs(
    workspace_id: UUID,
    *,
    body: PublicAppAccessTest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/app-workspaces/{workspace_id}/publication/access/test".format(
            workspace_id=quote(str(workspace_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | PublicAppAccessTestResult | None:
    if response.status_code == 200:
        response_200 = PublicAppAccessTestResult.from_dict(response.json())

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
) -> Response[HTTPValidationError | PublicAppAccessTestResult]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppAccessTest,
) -> Response[HTTPValidationError | PublicAppAccessTestResult]:
    """Test Public App Access

     Derive and fetch what the settings name, without saving them.

    A plain function, so FastAPI runs it on the threadpool: discovery and the
    key fetch are network calls.

    Args:
        workspace_id (UUID):
        body (PublicAppAccessTest): Settings to try. Leave the key location out to use what the
            preset derives.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | PublicAppAccessTestResult]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppAccessTest,
) -> HTTPValidationError | PublicAppAccessTestResult | None:
    """Test Public App Access

     Derive and fetch what the settings name, without saving them.

    A plain function, so FastAPI runs it on the threadpool: discovery and the
    key fetch are network calls.

    Args:
        workspace_id (UUID):
        body (PublicAppAccessTest): Settings to try. Leave the key location out to use what the
            preset derives.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | PublicAppAccessTestResult
    """

    return sync_detailed(
        workspace_id=workspace_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppAccessTest,
) -> Response[HTTPValidationError | PublicAppAccessTestResult]:
    """Test Public App Access

     Derive and fetch what the settings name, without saving them.

    A plain function, so FastAPI runs it on the threadpool: discovery and the
    key fetch are network calls.

    Args:
        workspace_id (UUID):
        body (PublicAppAccessTest): Settings to try. Leave the key location out to use what the
            preset derives.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | PublicAppAccessTestResult]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppAccessTest,
) -> HTTPValidationError | PublicAppAccessTestResult | None:
    """Test Public App Access

     Derive and fetch what the settings name, without saving them.

    A plain function, so FastAPI runs it on the threadpool: discovery and the
    key fetch are network calls.

    Args:
        workspace_id (UUID):
        body (PublicAppAccessTest): Settings to try. Leave the key location out to use what the
            preset derives.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | PublicAppAccessTestResult
    """

    return (
        await asyncio_detailed(
            workspace_id=workspace_id,
            client=client,
            body=body,
        )
    ).parsed
