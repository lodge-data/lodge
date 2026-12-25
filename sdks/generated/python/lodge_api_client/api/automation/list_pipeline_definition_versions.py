from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.managed_pipeline_definition_version_read import ManagedPipelineDefinitionVersionRead
from ...types import Response


def _get_kwargs(
    definition_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/admin/pipelines/definitions/{definition_id}/versions".format(
            definition_id=quote(str(definition_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[ManagedPipelineDefinitionVersionRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = ManagedPipelineDefinitionVersionRead.from_dict(response_200_item_data)

            response_200.append(response_200_item)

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
) -> Response[HTTPValidationError | list[ManagedPipelineDefinitionVersionRead]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    definition_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | list[ManagedPipelineDefinitionVersionRead]]:
    """List Definition Versions

     List immutable snapshots for a managed pipeline definition.

    Args:
        definition_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ManagedPipelineDefinitionVersionRead]]
    """

    kwargs = _get_kwargs(
        definition_id=definition_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    definition_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | list[ManagedPipelineDefinitionVersionRead] | None:
    """List Definition Versions

     List immutable snapshots for a managed pipeline definition.

    Args:
        definition_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ManagedPipelineDefinitionVersionRead]
    """

    return sync_detailed(
        definition_id=definition_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    definition_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | list[ManagedPipelineDefinitionVersionRead]]:
    """List Definition Versions

     List immutable snapshots for a managed pipeline definition.

    Args:
        definition_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ManagedPipelineDefinitionVersionRead]]
    """

    kwargs = _get_kwargs(
        definition_id=definition_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    definition_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | list[ManagedPipelineDefinitionVersionRead] | None:
    """List Definition Versions

     List immutable snapshots for a managed pipeline definition.

    Args:
        definition_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ManagedPipelineDefinitionVersionRead]
    """

    return (
        await asyncio_detailed(
            definition_id=definition_id,
            client=client,
        )
    ).parsed
