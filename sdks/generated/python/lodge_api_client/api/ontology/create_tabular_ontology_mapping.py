from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.mapping_create import MappingCreate
from ...models.tabular_ontology_mapping_read import TabularOntologyMappingRead
from ...types import Response


def _get_kwargs(
    project_id: UUID,
    *,
    body: MappingCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/ontology/tabular/mappings".format(
            project_id=quote(str(project_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TabularOntologyMappingRead | None:
    if response.status_code == 201:
        response_201 = TabularOntologyMappingRead.from_dict(response.json())

        return response_201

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
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: MappingCreate,
) -> Response[HTTPValidationError | TabularOntologyMappingRead]:
    """Create Tabular Ontology Mapping

     Create and activate a mapping from an operator-authored config.

    The proposal endpoint is still the audit primitive for generated
    suggestions, but manual UI flows should not need to generate a
    rule-based proposal just to unlock approval. This endpoint records
    a short manual proposal row, stamps the current schema fingerprint,
    and reuses the normal approval path so entity/relationship type
    creation, validation, versioning, and supersede behaviour stay
    identical.

    Args:
        project_id (UUID):
        body (MappingCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TabularOntologyMappingRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: MappingCreate,
) -> HTTPValidationError | TabularOntologyMappingRead | None:
    """Create Tabular Ontology Mapping

     Create and activate a mapping from an operator-authored config.

    The proposal endpoint is still the audit primitive for generated
    suggestions, but manual UI flows should not need to generate a
    rule-based proposal just to unlock approval. This endpoint records
    a short manual proposal row, stamps the current schema fingerprint,
    and reuses the normal approval path so entity/relationship type
    creation, validation, versioning, and supersede behaviour stay
    identical.

    Args:
        project_id (UUID):
        body (MappingCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TabularOntologyMappingRead
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: MappingCreate,
) -> Response[HTTPValidationError | TabularOntologyMappingRead]:
    """Create Tabular Ontology Mapping

     Create and activate a mapping from an operator-authored config.

    The proposal endpoint is still the audit primitive for generated
    suggestions, but manual UI flows should not need to generate a
    rule-based proposal just to unlock approval. This endpoint records
    a short manual proposal row, stamps the current schema fingerprint,
    and reuses the normal approval path so entity/relationship type
    creation, validation, versioning, and supersede behaviour stay
    identical.

    Args:
        project_id (UUID):
        body (MappingCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TabularOntologyMappingRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: MappingCreate,
) -> HTTPValidationError | TabularOntologyMappingRead | None:
    """Create Tabular Ontology Mapping

     Create and activate a mapping from an operator-authored config.

    The proposal endpoint is still the audit primitive for generated
    suggestions, but manual UI flows should not need to generate a
    rule-based proposal just to unlock approval. This endpoint records
    a short manual proposal row, stamps the current schema fingerprint,
    and reuses the normal approval path so entity/relationship type
    creation, validation, versioning, and supersede behaviour stay
    identical.

    Args:
        project_id (UUID):
        body (MappingCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TabularOntologyMappingRead
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            body=body,
        )
    ).parsed
