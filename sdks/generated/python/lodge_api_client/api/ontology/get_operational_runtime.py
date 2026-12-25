from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.operations_runtime_read import OperationsRuntimeRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    project_id: UUID,
    entity_type: None | str | Unset = UNSET,
    query: None | str | Unset = UNSET,
    limit: int | Unset = 200,
    offset: int | Unset = 0,
    include_type_counts: bool | Unset = True,
    include_related: bool | Unset = True,
    include_latest_run: bool | Unset = True,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    json_entity_type: None | str | Unset
    if isinstance(entity_type, Unset):
        json_entity_type = UNSET
    else:
        json_entity_type = entity_type
    params["entity_type"] = json_entity_type

    json_query: None | str | Unset
    if isinstance(query, Unset):
        json_query = UNSET
    else:
        json_query = query
    params["query"] = json_query

    params["limit"] = limit

    params["offset"] = offset

    params["include_type_counts"] = include_type_counts

    params["include_related"] = include_related

    params["include_latest_run"] = include_latest_run

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/operational-runtime",
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | OperationsRuntimeRead | None:
    if response.status_code == 200:
        response_200 = OperationsRuntimeRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | OperationsRuntimeRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    entity_type: None | str | Unset = UNSET,
    query: None | str | Unset = UNSET,
    limit: int | Unset = 200,
    offset: int | Unset = 0,
    include_type_counts: bool | Unset = True,
    include_related: bool | Unset = True,
    include_latest_run: bool | Unset = True,
) -> Response[HTTPValidationError | OperationsRuntimeRead]:
    """Get Operational Runtime

     Return a server-hydrated operational page with state, actions, and links.

    Args:
        project_id (UUID):
        entity_type (None | str | Unset):
        query (None | str | Unset):
        limit (int | Unset):  Default: 200.
        offset (int | Unset):  Default: 0.
        include_type_counts (bool | Unset):  Default: True.
        include_related (bool | Unset):  Default: True.
        include_latest_run (bool | Unset):  Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | OperationsRuntimeRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        entity_type=entity_type,
        query=query,
        limit=limit,
        offset=offset,
        include_type_counts=include_type_counts,
        include_related=include_related,
        include_latest_run=include_latest_run,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    entity_type: None | str | Unset = UNSET,
    query: None | str | Unset = UNSET,
    limit: int | Unset = 200,
    offset: int | Unset = 0,
    include_type_counts: bool | Unset = True,
    include_related: bool | Unset = True,
    include_latest_run: bool | Unset = True,
) -> HTTPValidationError | OperationsRuntimeRead | None:
    """Get Operational Runtime

     Return a server-hydrated operational page with state, actions, and links.

    Args:
        project_id (UUID):
        entity_type (None | str | Unset):
        query (None | str | Unset):
        limit (int | Unset):  Default: 200.
        offset (int | Unset):  Default: 0.
        include_type_counts (bool | Unset):  Default: True.
        include_related (bool | Unset):  Default: True.
        include_latest_run (bool | Unset):  Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | OperationsRuntimeRead
    """

    return sync_detailed(
        client=client,
        project_id=project_id,
        entity_type=entity_type,
        query=query,
        limit=limit,
        offset=offset,
        include_type_counts=include_type_counts,
        include_related=include_related,
        include_latest_run=include_latest_run,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    entity_type: None | str | Unset = UNSET,
    query: None | str | Unset = UNSET,
    limit: int | Unset = 200,
    offset: int | Unset = 0,
    include_type_counts: bool | Unset = True,
    include_related: bool | Unset = True,
    include_latest_run: bool | Unset = True,
) -> Response[HTTPValidationError | OperationsRuntimeRead]:
    """Get Operational Runtime

     Return a server-hydrated operational page with state, actions, and links.

    Args:
        project_id (UUID):
        entity_type (None | str | Unset):
        query (None | str | Unset):
        limit (int | Unset):  Default: 200.
        offset (int | Unset):  Default: 0.
        include_type_counts (bool | Unset):  Default: True.
        include_related (bool | Unset):  Default: True.
        include_latest_run (bool | Unset):  Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | OperationsRuntimeRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        entity_type=entity_type,
        query=query,
        limit=limit,
        offset=offset,
        include_type_counts=include_type_counts,
        include_related=include_related,
        include_latest_run=include_latest_run,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    entity_type: None | str | Unset = UNSET,
    query: None | str | Unset = UNSET,
    limit: int | Unset = 200,
    offset: int | Unset = 0,
    include_type_counts: bool | Unset = True,
    include_related: bool | Unset = True,
    include_latest_run: bool | Unset = True,
) -> HTTPValidationError | OperationsRuntimeRead | None:
    """Get Operational Runtime

     Return a server-hydrated operational page with state, actions, and links.

    Args:
        project_id (UUID):
        entity_type (None | str | Unset):
        query (None | str | Unset):
        limit (int | Unset):  Default: 200.
        offset (int | Unset):  Default: 0.
        include_type_counts (bool | Unset):  Default: True.
        include_related (bool | Unset):  Default: True.
        include_latest_run (bool | Unset):  Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | OperationsRuntimeRead
    """

    return (
        await asyncio_detailed(
            client=client,
            project_id=project_id,
            entity_type=entity_type,
            query=query,
            limit=limit,
            offset=offset,
            include_type_counts=include_type_counts,
            include_related=include_related,
            include_latest_run=include_latest_run,
        )
    ).parsed
