from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.materialize_body import MaterializeBody
from ...models.tabular_ontology_materialization_run_read import TabularOntologyMaterializationRunRead
from ...types import Response


def _get_kwargs(
    mapping_id: UUID,
    *,
    body: MaterializeBody,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/tabular/mappings/{mapping_id}/materialize".format(
            mapping_id=quote(str(mapping_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TabularOntologyMaterializationRunRead | None:
    if response.status_code == 200:
        response_200 = TabularOntologyMaterializationRunRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | TabularOntologyMaterializationRunRead]:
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
    body: MaterializeBody,
) -> Response[HTTPValidationError | TabularOntologyMaterializationRunRead]:
    """Materialize Tabular Mapping

    Args:
        mapping_id (UUID):
        body (MaterializeBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TabularOntologyMaterializationRunRead]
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
    body: MaterializeBody,
) -> HTTPValidationError | TabularOntologyMaterializationRunRead | None:
    """Materialize Tabular Mapping

    Args:
        mapping_id (UUID):
        body (MaterializeBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TabularOntologyMaterializationRunRead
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
    body: MaterializeBody,
) -> Response[HTTPValidationError | TabularOntologyMaterializationRunRead]:
    """Materialize Tabular Mapping

    Args:
        mapping_id (UUID):
        body (MaterializeBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TabularOntologyMaterializationRunRead]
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
    body: MaterializeBody,
) -> HTTPValidationError | TabularOntologyMaterializationRunRead | None:
    """Materialize Tabular Mapping

    Args:
        mapping_id (UUID):
        body (MaterializeBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TabularOntologyMaterializationRunRead
    """

    return (
        await asyncio_detailed(
            mapping_id=mapping_id,
            client=client,
            body=body,
        )
    ).parsed
