from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.managed_pipeline_definition_read import ManagedPipelineDefinitionRead
from ...types import Response


def _get_kwargs(
    definition_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/pipelines/definitions/{definition_id}/pause".format(
            definition_id=quote(str(definition_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | ManagedPipelineDefinitionRead | None:
    if response.status_code == 200:
        response_200 = ManagedPipelineDefinitionRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | ManagedPipelineDefinitionRead]:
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
) -> Response[HTTPValidationError | ManagedPipelineDefinitionRead]:
    """Pause Definition

     Stop this automation's automatic triggers. Manual runs still work.

    Args:
        definition_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ManagedPipelineDefinitionRead]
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
) -> HTTPValidationError | ManagedPipelineDefinitionRead | None:
    """Pause Definition

     Stop this automation's automatic triggers. Manual runs still work.

    Args:
        definition_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ManagedPipelineDefinitionRead
    """

    return sync_detailed(
        definition_id=definition_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    definition_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | ManagedPipelineDefinitionRead]:
    """Pause Definition

     Stop this automation's automatic triggers. Manual runs still work.

    Args:
        definition_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ManagedPipelineDefinitionRead]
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
) -> HTTPValidationError | ManagedPipelineDefinitionRead | None:
    """Pause Definition

     Stop this automation's automatic triggers. Manual runs still work.

    Args:
        definition_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ManagedPipelineDefinitionRead
    """

    return (
        await asyncio_detailed(
            definition_id=definition_id,
            client=client,
        )
    ).parsed
