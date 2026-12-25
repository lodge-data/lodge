from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.mapping_retire_body import MappingRetireBody
from ...models.tabular_ontology_mapping_read import TabularOntologyMappingRead
from ...types import Response


def _get_kwargs(
    mapping_id: UUID,
    *,
    body: MappingRetireBody,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/tabular/mappings/{mapping_id}/retire".format(
            mapping_id=quote(str(mapping_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TabularOntologyMappingRead | None:
    if response.status_code == 200:
        response_200 = TabularOntologyMappingRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | TabularOntologyMappingRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    mapping_id: UUID,
    *,
    client: AuthenticatedClient,
    body: MappingRetireBody,
) -> Response[HTTPValidationError | TabularOntologyMappingRead]:
    """Retire Mapping

     Stop an active mapping from materializing; repeat calls return its current state.

    The entities and relationships it already wrote stay. On a branch a Main mapping
    is retired only in the branch until it merges.

    Args:
        mapping_id (UUID):
        body (MappingRetireBody): Retire an active mapping; its outputs stay until a purge run
            removes them.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TabularOntologyMappingRead]
    """

    kwargs = _get_kwargs(
        mapping_id=mapping_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    mapping_id: UUID,
    *,
    client: AuthenticatedClient,
    body: MappingRetireBody,
) -> HTTPValidationError | TabularOntologyMappingRead | None:
    """Retire Mapping

     Stop an active mapping from materializing; repeat calls return its current state.

    The entities and relationships it already wrote stay. On a branch a Main mapping
    is retired only in the branch until it merges.

    Args:
        mapping_id (UUID):
        body (MappingRetireBody): Retire an active mapping; its outputs stay until a purge run
            removes them.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TabularOntologyMappingRead
    """

    return sync_detailed(
        mapping_id=mapping_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    mapping_id: UUID,
    *,
    client: AuthenticatedClient,
    body: MappingRetireBody,
) -> Response[HTTPValidationError | TabularOntologyMappingRead]:
    """Retire Mapping

     Stop an active mapping from materializing; repeat calls return its current state.

    The entities and relationships it already wrote stay. On a branch a Main mapping
    is retired only in the branch until it merges.

    Args:
        mapping_id (UUID):
        body (MappingRetireBody): Retire an active mapping; its outputs stay until a purge run
            removes them.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TabularOntologyMappingRead]
    """

    kwargs = _get_kwargs(
        mapping_id=mapping_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    mapping_id: UUID,
    *,
    client: AuthenticatedClient,
    body: MappingRetireBody,
) -> HTTPValidationError | TabularOntologyMappingRead | None:
    """Retire Mapping

     Stop an active mapping from materializing; repeat calls return its current state.

    The entities and relationships it already wrote stay. On a branch a Main mapping
    is retired only in the branch until it merges.

    Args:
        mapping_id (UUID):
        body (MappingRetireBody): Retire an active mapping; its outputs stay until a purge run
            removes them.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TabularOntologyMappingRead
    """

    return (
        await asyncio_detailed(
            mapping_id=mapping_id,
            client=client,
            body=body,
        )
    ).parsed
