from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.geo_placement_page_read import GeoPlacementPageRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    type_id: UUID,
    *,
    project_id: UUID,
    cursor: None | Unset | UUID = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    json_cursor: None | str | Unset
    if isinstance(cursor, Unset):
        json_cursor = UNSET
    elif isinstance(cursor, UUID):
        json_cursor = str(cursor)
    else:
        json_cursor = cursor
    params["cursor"] = json_cursor

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/entity-types/{type_id}/place-geometry".format(
            type_id=quote(str(type_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> GeoPlacementPageRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = GeoPlacementPageRead.from_dict(response.json())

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
) -> Response[GeoPlacementPageRead | HTTPValidationError]:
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
    project_id: UUID,
    cursor: None | Unset | UUID = UNSET,
) -> Response[GeoPlacementPageRead | HTTPValidationError]:
    """Place Geometry

     Place one bounded slice of a geo-bound type's entities.

    The route for a type too large to place inside the type write, which is
    refused with 413. Each call commits its own slice and returns the cursor for
    the next, so a pass over hundreds of thousands of entities never holds one
    long transaction. Callers repeat until ``done``.

    Slice size is server-controlled: a client cannot ask for a bigger one, so no
    request can be made to hold a transaction open for an arbitrary span.

    Placement is an upsert keyed on the entity, so re-sending a cursor that was
    already applied is a no-op rather than a corruption -- a client that loses
    its place may restart from the beginning and pay only the work.

    Args:
        type_id (UUID):
        project_id (UUID):
        cursor (None | Unset | UUID): ``next_cursor`` from the previous call; omit for the first.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[GeoPlacementPageRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        type_id=type_id,
        project_id=project_id,
        cursor=cursor,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    type_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    cursor: None | Unset | UUID = UNSET,
) -> GeoPlacementPageRead | HTTPValidationError | None:
    """Place Geometry

     Place one bounded slice of a geo-bound type's entities.

    The route for a type too large to place inside the type write, which is
    refused with 413. Each call commits its own slice and returns the cursor for
    the next, so a pass over hundreds of thousands of entities never holds one
    long transaction. Callers repeat until ``done``.

    Slice size is server-controlled: a client cannot ask for a bigger one, so no
    request can be made to hold a transaction open for an arbitrary span.

    Placement is an upsert keyed on the entity, so re-sending a cursor that was
    already applied is a no-op rather than a corruption -- a client that loses
    its place may restart from the beginning and pay only the work.

    Args:
        type_id (UUID):
        project_id (UUID):
        cursor (None | Unset | UUID): ``next_cursor`` from the previous call; omit for the first.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        GeoPlacementPageRead | HTTPValidationError
    """

    return sync_detailed(
        type_id=type_id,
        client=client,
        project_id=project_id,
        cursor=cursor,
    ).parsed


async def asyncio_detailed(
    type_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    cursor: None | Unset | UUID = UNSET,
) -> Response[GeoPlacementPageRead | HTTPValidationError]:
    """Place Geometry

     Place one bounded slice of a geo-bound type's entities.

    The route for a type too large to place inside the type write, which is
    refused with 413. Each call commits its own slice and returns the cursor for
    the next, so a pass over hundreds of thousands of entities never holds one
    long transaction. Callers repeat until ``done``.

    Slice size is server-controlled: a client cannot ask for a bigger one, so no
    request can be made to hold a transaction open for an arbitrary span.

    Placement is an upsert keyed on the entity, so re-sending a cursor that was
    already applied is a no-op rather than a corruption -- a client that loses
    its place may restart from the beginning and pay only the work.

    Args:
        type_id (UUID):
        project_id (UUID):
        cursor (None | Unset | UUID): ``next_cursor`` from the previous call; omit for the first.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[GeoPlacementPageRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        type_id=type_id,
        project_id=project_id,
        cursor=cursor,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    type_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    cursor: None | Unset | UUID = UNSET,
) -> GeoPlacementPageRead | HTTPValidationError | None:
    """Place Geometry

     Place one bounded slice of a geo-bound type's entities.

    The route for a type too large to place inside the type write, which is
    refused with 413. Each call commits its own slice and returns the cursor for
    the next, so a pass over hundreds of thousands of entities never holds one
    long transaction. Callers repeat until ``done``.

    Slice size is server-controlled: a client cannot ask for a bigger one, so no
    request can be made to hold a transaction open for an arbitrary span.

    Placement is an upsert keyed on the entity, so re-sending a cursor that was
    already applied is a no-op rather than a corruption -- a client that loses
    its place may restart from the beginning and pay only the work.

    Args:
        type_id (UUID):
        project_id (UUID):
        cursor (None | Unset | UUID): ``next_cursor`` from the previous call; omit for the first.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        GeoPlacementPageRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            type_id=type_id,
            client=client,
            project_id=project_id,
            cursor=cursor,
        )
    ).parsed
