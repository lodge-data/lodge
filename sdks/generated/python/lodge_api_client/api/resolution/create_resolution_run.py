from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_resolution_run_create import EntityResolutionRunCreate
from ...models.entity_resolution_run_read import EntityResolutionRunRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    body: EntityResolutionRunCreate,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_branch_id, Unset):
        headers["X-Lodge-Branch-Id"] = x_lodge_branch_id

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/entity-resolution-runs",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityResolutionRunRead | HTTPValidationError | None:
    if response.status_code == 201:
        response_201 = EntityResolutionRunRead.from_dict(response.json())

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
) -> Response[EntityResolutionRunRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: EntityResolutionRunCreate,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[EntityResolutionRunRead | HTTPValidationError]:
    """Create Resolution Run

     Create a queued run and enqueue the resolution worker to execute it.

    The pipeline runs in the worker (a large corpus takes hours -- far past any
    HTTP timeout); this handler only validates the contract, persists the
    queued row, and enqueues. Progress streams into the run's ``progress``
    column, which the list/detail endpoints return for polling.

    Args:
        x_lodge_branch_id (None | Unset | UUID):
        body (EntityResolutionRunCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityResolutionRunRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: EntityResolutionRunCreate,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> EntityResolutionRunRead | HTTPValidationError | None:
    """Create Resolution Run

     Create a queued run and enqueue the resolution worker to execute it.

    The pipeline runs in the worker (a large corpus takes hours -- far past any
    HTTP timeout); this handler only validates the contract, persists the
    queued row, and enqueues. Progress streams into the run's ``progress``
    column, which the list/detail endpoints return for polling.

    Args:
        x_lodge_branch_id (None | Unset | UUID):
        body (EntityResolutionRunCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityResolutionRunRead | HTTPValidationError
    """

    return sync_detailed(
        client=client,
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: EntityResolutionRunCreate,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[EntityResolutionRunRead | HTTPValidationError]:
    """Create Resolution Run

     Create a queued run and enqueue the resolution worker to execute it.

    The pipeline runs in the worker (a large corpus takes hours -- far past any
    HTTP timeout); this handler only validates the contract, persists the
    queued row, and enqueues. Progress streams into the run's ``progress``
    column, which the list/detail endpoints return for polling.

    Args:
        x_lodge_branch_id (None | Unset | UUID):
        body (EntityResolutionRunCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityResolutionRunRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: EntityResolutionRunCreate,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> EntityResolutionRunRead | HTTPValidationError | None:
    """Create Resolution Run

     Create a queued run and enqueue the resolution worker to execute it.

    The pipeline runs in the worker (a large corpus takes hours -- far past any
    HTTP timeout); this handler only validates the contract, persists the
    queued row, and enqueues. Progress streams into the run's ``progress``
    column, which the list/detail endpoints return for polling.

    Args:
        x_lodge_branch_id (None | Unset | UUID):
        body (EntityResolutionRunCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityResolutionRunRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            x_lodge_branch_id=x_lodge_branch_id,
        )
    ).parsed
