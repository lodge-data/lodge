from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_resolution_run_read import EntityResolutionRunRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    run_id: UUID,
    *,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_branch_id, Unset):
        headers["X-Lodge-Branch-Id"] = x_lodge_branch_id

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/admin/entity-resolution-runs/{run_id}".format(
            run_id=quote(str(run_id), safe=""),
        ),
    }

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityResolutionRunRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityResolutionRunRead.from_dict(response.json())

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
) -> Response[EntityResolutionRunRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[EntityResolutionRunRead | HTTPValidationError]:
    """Get Resolution Run

    Args:
        run_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityResolutionRunRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        run_id=run_id,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> EntityResolutionRunRead | HTTPValidationError | None:
    """Get Resolution Run

    Args:
        run_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityResolutionRunRead | HTTPValidationError
    """

    return sync_detailed(
        run_id=run_id,
        client=client,
        x_lodge_branch_id=x_lodge_branch_id,
    ).parsed


async def asyncio_detailed(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[EntityResolutionRunRead | HTTPValidationError]:
    """Get Resolution Run

    Args:
        run_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityResolutionRunRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        run_id=run_id,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> EntityResolutionRunRead | HTTPValidationError | None:
    """Get Resolution Run

    Args:
        run_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityResolutionRunRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            run_id=run_id,
            client=client,
            x_lodge_branch_id=x_lodge_branch_id,
        )
    ).parsed
