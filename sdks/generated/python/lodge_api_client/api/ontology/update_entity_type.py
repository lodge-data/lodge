from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_type_read import EntityTypeRead
from ...models.entity_type_update import EntityTypeUpdate
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response


def _get_kwargs(
    type_id: UUID,
    *,
    body: EntityTypeUpdate,
    project_id: UUID,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/admin/entity-types/{type_id}".format(
            type_id=quote(str(type_id), safe=""),
        ),
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityTypeRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityTypeRead.from_dict(response.json())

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
) -> Response[EntityTypeRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    type_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityTypeUpdate,
    project_id: UUID,
) -> Response[EntityTypeRead | HTTPValidationError]:
    """Update

    Args:
        type_id (UUID):
        project_id (UUID):
        body (EntityTypeUpdate): Partial update — ``None`` means "don't touch". Cannot
            rotate ``name`` or ``tenant_id`` (scope-immutable; rotation
            requires DELETE + create).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityTypeRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        type_id=type_id,
        body=body,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    type_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityTypeUpdate,
    project_id: UUID,
) -> EntityTypeRead | HTTPValidationError | None:
    """Update

    Args:
        type_id (UUID):
        project_id (UUID):
        body (EntityTypeUpdate): Partial update — ``None`` means "don't touch". Cannot
            rotate ``name`` or ``tenant_id`` (scope-immutable; rotation
            requires DELETE + create).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityTypeRead | HTTPValidationError
    """

    return sync_detailed(
        type_id=type_id,
        client=client,
        body=body,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    type_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityTypeUpdate,
    project_id: UUID,
) -> Response[EntityTypeRead | HTTPValidationError]:
    """Update

    Args:
        type_id (UUID):
        project_id (UUID):
        body (EntityTypeUpdate): Partial update — ``None`` means "don't touch". Cannot
            rotate ``name`` or ``tenant_id`` (scope-immutable; rotation
            requires DELETE + create).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityTypeRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        type_id=type_id,
        body=body,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    type_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityTypeUpdate,
    project_id: UUID,
) -> EntityTypeRead | HTTPValidationError | None:
    """Update

    Args:
        type_id (UUID):
        project_id (UUID):
        body (EntityTypeUpdate): Partial update — ``None`` means "don't touch". Cannot
            rotate ``name`` or ``tenant_id`` (scope-immutable; rotation
            requires DELETE + create).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityTypeRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            type_id=type_id,
            client=client,
            body=body,
            project_id=project_id,
        )
    ).parsed
