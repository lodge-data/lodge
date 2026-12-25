from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_facets import EntityFacets
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    project_id: UUID,
    include_all: bool | Unset = False,
    top_values_limit: int | Unset = 10,
    include_property_stats: bool | Unset = True,
    include_properties: bool | Unset = True,
    property_key: None | str | Unset = UNSET,
    include_entity_types: bool | Unset = True,
    include_type_counts: bool | Unset = True,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    params["include_all"] = include_all

    params["top_values_limit"] = top_values_limit

    params["include_property_stats"] = include_property_stats

    params["include_properties"] = include_properties

    json_property_key: None | str | Unset
    if isinstance(property_key, Unset):
        json_property_key = UNSET
    else:
        json_property_key = property_key
    params["property_key"] = json_property_key

    params["include_entity_types"] = include_entity_types

    params["include_type_counts"] = include_type_counts

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/entities/facets",
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityFacets | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityFacets.from_dict(response.json())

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
) -> Response[EntityFacets | HTTPValidationError]:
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
    include_all: bool | Unset = False,
    top_values_limit: int | Unset = 10,
    include_property_stats: bool | Unset = True,
    include_properties: bool | Unset = True,
    property_key: None | str | Unset = UNSET,
    include_entity_types: bool | Unset = True,
    include_type_counts: bool | Unset = True,
) -> Response[EntityFacets | HTTPValidationError]:
    """Get Entity Facets

     Filter vocabulary for entity browsing surfaces: entity types with
    counts plus the project's filterable canonical properties with observed
    values. Counts and values cover only records the caller can read and the
    ``aggregate`` operation admits.

    Type counts default to world-only so the type filter matches the world-only
    listing; ``include_all=true`` counts every stratum.

    Args:
        project_id (UUID):
        include_all (bool | Unset):  Default: False.
        top_values_limit (int | Unset):  Default: 10.
        include_property_stats (bool | Unset):  Default: True.
        include_properties (bool | Unset): Include property metadata; false returns only type
            counts and data age. Default: True.
        property_key (None | str | Unset):
        include_entity_types (bool | Unset):  Default: True.
        include_type_counts (bool | Unset): False discovers readable type names without counting
            all records; count and latest_at are null. Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityFacets | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_all=include_all,
        top_values_limit=top_values_limit,
        include_property_stats=include_property_stats,
        include_properties=include_properties,
        property_key=property_key,
        include_entity_types=include_entity_types,
        include_type_counts=include_type_counts,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_all: bool | Unset = False,
    top_values_limit: int | Unset = 10,
    include_property_stats: bool | Unset = True,
    include_properties: bool | Unset = True,
    property_key: None | str | Unset = UNSET,
    include_entity_types: bool | Unset = True,
    include_type_counts: bool | Unset = True,
) -> EntityFacets | HTTPValidationError | None:
    """Get Entity Facets

     Filter vocabulary for entity browsing surfaces: entity types with
    counts plus the project's filterable canonical properties with observed
    values. Counts and values cover only records the caller can read and the
    ``aggregate`` operation admits.

    Type counts default to world-only so the type filter matches the world-only
    listing; ``include_all=true`` counts every stratum.

    Args:
        project_id (UUID):
        include_all (bool | Unset):  Default: False.
        top_values_limit (int | Unset):  Default: 10.
        include_property_stats (bool | Unset):  Default: True.
        include_properties (bool | Unset): Include property metadata; false returns only type
            counts and data age. Default: True.
        property_key (None | str | Unset):
        include_entity_types (bool | Unset):  Default: True.
        include_type_counts (bool | Unset): False discovers readable type names without counting
            all records; count and latest_at are null. Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityFacets | HTTPValidationError
    """

    return sync_detailed(
        client=client,
        project_id=project_id,
        include_all=include_all,
        top_values_limit=top_values_limit,
        include_property_stats=include_property_stats,
        include_properties=include_properties,
        property_key=property_key,
        include_entity_types=include_entity_types,
        include_type_counts=include_type_counts,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_all: bool | Unset = False,
    top_values_limit: int | Unset = 10,
    include_property_stats: bool | Unset = True,
    include_properties: bool | Unset = True,
    property_key: None | str | Unset = UNSET,
    include_entity_types: bool | Unset = True,
    include_type_counts: bool | Unset = True,
) -> Response[EntityFacets | HTTPValidationError]:
    """Get Entity Facets

     Filter vocabulary for entity browsing surfaces: entity types with
    counts plus the project's filterable canonical properties with observed
    values. Counts and values cover only records the caller can read and the
    ``aggregate`` operation admits.

    Type counts default to world-only so the type filter matches the world-only
    listing; ``include_all=true`` counts every stratum.

    Args:
        project_id (UUID):
        include_all (bool | Unset):  Default: False.
        top_values_limit (int | Unset):  Default: 10.
        include_property_stats (bool | Unset):  Default: True.
        include_properties (bool | Unset): Include property metadata; false returns only type
            counts and data age. Default: True.
        property_key (None | str | Unset):
        include_entity_types (bool | Unset):  Default: True.
        include_type_counts (bool | Unset): False discovers readable type names without counting
            all records; count and latest_at are null. Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityFacets | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_all=include_all,
        top_values_limit=top_values_limit,
        include_property_stats=include_property_stats,
        include_properties=include_properties,
        property_key=property_key,
        include_entity_types=include_entity_types,
        include_type_counts=include_type_counts,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_all: bool | Unset = False,
    top_values_limit: int | Unset = 10,
    include_property_stats: bool | Unset = True,
    include_properties: bool | Unset = True,
    property_key: None | str | Unset = UNSET,
    include_entity_types: bool | Unset = True,
    include_type_counts: bool | Unset = True,
) -> EntityFacets | HTTPValidationError | None:
    """Get Entity Facets

     Filter vocabulary for entity browsing surfaces: entity types with
    counts plus the project's filterable canonical properties with observed
    values. Counts and values cover only records the caller can read and the
    ``aggregate`` operation admits.

    Type counts default to world-only so the type filter matches the world-only
    listing; ``include_all=true`` counts every stratum.

    Args:
        project_id (UUID):
        include_all (bool | Unset):  Default: False.
        top_values_limit (int | Unset):  Default: 10.
        include_property_stats (bool | Unset):  Default: True.
        include_properties (bool | Unset): Include property metadata; false returns only type
            counts and data age. Default: True.
        property_key (None | str | Unset):
        include_entity_types (bool | Unset):  Default: True.
        include_type_counts (bool | Unset): False discovers readable type names without counting
            all records; count and latest_at are null. Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityFacets | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            client=client,
            project_id=project_id,
            include_all=include_all,
            top_values_limit=top_values_limit,
            include_property_stats=include_property_stats,
            include_properties=include_properties,
            property_key=property_key,
            include_entity_types=include_entity_types,
            include_type_counts=include_type_counts,
        )
    ).parsed
