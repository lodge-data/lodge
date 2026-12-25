from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.operation_type_read import OperationTypeRead
from ...models.operation_type_update import OperationTypeUpdate
from ...types import Response


def _get_kwargs(
    operation_type_id: UUID,
    *,
    body: OperationTypeUpdate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/ontology/operation-types/{operation_type_id}".format(
            operation_type_id=quote(str(operation_type_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | OperationTypeRead | None:
    if response.status_code == 200:
        response_200 = OperationTypeRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | OperationTypeRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    operation_type_id: UUID,
    *,
    client: AuthenticatedClient,
    body: OperationTypeUpdate,
) -> Response[HTTPValidationError | OperationTypeRead]:
    """Patch Operation Type

    Args:
        operation_type_id (UUID):
        body (OperationTypeUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | OperationTypeRead]
    """

    kwargs = _get_kwargs(
        operation_type_id=operation_type_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    operation_type_id: UUID,
    *,
    client: AuthenticatedClient,
    body: OperationTypeUpdate,
) -> HTTPValidationError | OperationTypeRead | None:
    """Patch Operation Type

    Args:
        operation_type_id (UUID):
        body (OperationTypeUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | OperationTypeRead
    """

    return sync_detailed(
        operation_type_id=operation_type_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    operation_type_id: UUID,
    *,
    client: AuthenticatedClient,
    body: OperationTypeUpdate,
) -> Response[HTTPValidationError | OperationTypeRead]:
    """Patch Operation Type

    Args:
        operation_type_id (UUID):
        body (OperationTypeUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | OperationTypeRead]
    """

    kwargs = _get_kwargs(
        operation_type_id=operation_type_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    operation_type_id: UUID,
    *,
    client: AuthenticatedClient,
    body: OperationTypeUpdate,
) -> HTTPValidationError | OperationTypeRead | None:
    """Patch Operation Type

    Args:
        operation_type_id (UUID):
        body (OperationTypeUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | OperationTypeRead
    """

    return (
        await asyncio_detailed(
            operation_type_id=operation_type_id,
            client=client,
            body=body,
        )
    ).parsed
