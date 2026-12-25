from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.tabular_ontology_mapping_read import TabularOntologyMappingRead
from ...types import Response


def _get_kwargs(
    mapping_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/tabular/mappings/{mapping_id}/pause".format(
            mapping_id=quote(str(mapping_id), safe=""),
        ),
    }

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
) -> Response[HTTPValidationError | TabularOntologyMappingRead]:
    """Pause Mapping

     Stop this mapping's automatic re-runs. Manual runs still work.

    Scheduled refreshes, source-sync triggers, pipeline steps and automatic
    repairs stop, and their runs still waiting in the queue are cancelled. A
    run already in progress finishes. The mapping stays active and keeps its
    outputs. Repeat calls return its current state.

    Args:
        mapping_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TabularOntologyMappingRead]
    """

    kwargs = _get_kwargs(
        mapping_id=mapping_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    mapping_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | TabularOntologyMappingRead | None:
    """Pause Mapping

     Stop this mapping's automatic re-runs. Manual runs still work.

    Scheduled refreshes, source-sync triggers, pipeline steps and automatic
    repairs stop, and their runs still waiting in the queue are cancelled. A
    run already in progress finishes. The mapping stays active and keeps its
    outputs. Repeat calls return its current state.

    Args:
        mapping_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TabularOntologyMappingRead
    """

    return sync_detailed(
        mapping_id=mapping_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    mapping_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | TabularOntologyMappingRead]:
    """Pause Mapping

     Stop this mapping's automatic re-runs. Manual runs still work.

    Scheduled refreshes, source-sync triggers, pipeline steps and automatic
    repairs stop, and their runs still waiting in the queue are cancelled. A
    run already in progress finishes. The mapping stays active and keeps its
    outputs. Repeat calls return its current state.

    Args:
        mapping_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TabularOntologyMappingRead]
    """

    kwargs = _get_kwargs(
        mapping_id=mapping_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    mapping_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | TabularOntologyMappingRead | None:
    """Pause Mapping

     Stop this mapping's automatic re-runs. Manual runs still work.

    Scheduled refreshes, source-sync triggers, pipeline steps and automatic
    repairs stop, and their runs still waiting in the queue are cancelled. A
    run already in progress finishes. The mapping stays active and keeps its
    outputs. Repeat calls return its current state.

    Args:
        mapping_id (UUID):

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
        )
    ).parsed
