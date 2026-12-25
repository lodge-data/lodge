from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.tabular_ontology_materialization_run_read import TabularOntologyMaterializationRunRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    mapping_id: UUID,
    *,
    limit: int | Unset = 10,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["limit"] = limit

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/tabular/mappings/{mapping_id}/runs".format(
            mapping_id=quote(str(mapping_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[TabularOntologyMaterializationRunRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = TabularOntologyMaterializationRunRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[TabularOntologyMaterializationRunRead]]:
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
    limit: int | Unset = 10,
) -> Response[HTTPValidationError | list[TabularOntologyMaterializationRunRead]]:
    """List Tabular Mapping Runs

     Recent materialization runs for a mapping, newest first.

    Backs the inline-expansion view on /admin/pipelines: shows the
    operator the actual entity counts and timestamps that prove the
    connector -> table -> mapping -> entities pipeline is working.

    Args:
        mapping_id (UUID):
        limit (int | Unset):  Default: 10.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[TabularOntologyMaterializationRunRead]]
    """

    kwargs = _get_kwargs(
        mapping_id=mapping_id,
        limit=limit,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    mapping_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 10,
) -> HTTPValidationError | list[TabularOntologyMaterializationRunRead] | None:
    """List Tabular Mapping Runs

     Recent materialization runs for a mapping, newest first.

    Backs the inline-expansion view on /admin/pipelines: shows the
    operator the actual entity counts and timestamps that prove the
    connector -> table -> mapping -> entities pipeline is working.

    Args:
        mapping_id (UUID):
        limit (int | Unset):  Default: 10.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[TabularOntologyMaterializationRunRead]
    """

    return sync_detailed(
        mapping_id=mapping_id,
        client=client,
        limit=limit,
    ).parsed


async def asyncio_detailed(
    mapping_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 10,
) -> Response[HTTPValidationError | list[TabularOntologyMaterializationRunRead]]:
    """List Tabular Mapping Runs

     Recent materialization runs for a mapping, newest first.

    Backs the inline-expansion view on /admin/pipelines: shows the
    operator the actual entity counts and timestamps that prove the
    connector -> table -> mapping -> entities pipeline is working.

    Args:
        mapping_id (UUID):
        limit (int | Unset):  Default: 10.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[TabularOntologyMaterializationRunRead]]
    """

    kwargs = _get_kwargs(
        mapping_id=mapping_id,
        limit=limit,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    mapping_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 10,
) -> HTTPValidationError | list[TabularOntologyMaterializationRunRead] | None:
    """List Tabular Mapping Runs

     Recent materialization runs for a mapping, newest first.

    Backs the inline-expansion view on /admin/pipelines: shows the
    operator the actual entity counts and timestamps that prove the
    connector -> table -> mapping -> entities pipeline is working.

    Args:
        mapping_id (UUID):
        limit (int | Unset):  Default: 10.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[TabularOntologyMaterializationRunRead]
    """

    return (
        await asyncio_detailed(
            mapping_id=mapping_id,
            client=client,
            limit=limit,
        )
    ).parsed
