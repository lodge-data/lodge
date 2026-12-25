from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_facets import EntityFacets
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    token: str,
    *,
    include_all: bool | Unset = False,
    top_values_limit: int | Unset = 10,
    include_property_stats: bool | Unset = True,
    include_properties: bool | Unset = True,
    property_key: None | str | Unset = UNSET,
    include_entity_types: bool | Unset = True,
    include_type_counts: bool | Unset = True,
    project_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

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

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}/ontology/entities/facets".format(
            token=quote(str(token), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | EntityFacets | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityFacets.from_dict(response.json())

        return response_200

    if response.status_code == 401:
        response_401 = cast(Any, None)
        return response_401

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[Any | EntityFacets | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    include_all: bool | Unset = False,
    top_values_limit: int | Unset = 10,
    include_property_stats: bool | Unset = True,
    include_properties: bool | Unset = True,
    property_key: None | str | Unset = UNSET,
    include_entity_types: bool | Unset = True,
    include_type_counts: bool | Unset = True,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | EntityFacets | HTTPValidationError]:
    """Public App Entity Facets

     Filter vocabulary for entity browsing surfaces: entity types with
    counts plus the project's filterable canonical properties with observed
    values. Counts and values cover only records the caller can read and the
    ``aggregate`` operation admits.

    Type counts default to world-only so the type filter matches the world-only
    listing; ``include_all=true`` counts every stratum.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        include_all (bool | Unset):  Default: False.
        top_values_limit (int | Unset):  Default: 10.
        include_property_stats (bool | Unset):  Default: True.
        include_properties (bool | Unset): Include property metadata; false returns only type
            counts and data age. Default: True.
        property_key (None | str | Unset):
        include_entity_types (bool | Unset):  Default: True.
        include_type_counts (bool | Unset): False discovers readable type names without counting
            all records; count and latest_at are null. Default: True.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EntityFacets | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        include_all=include_all,
        top_values_limit=top_values_limit,
        include_property_stats=include_property_stats,
        include_properties=include_properties,
        property_key=property_key,
        include_entity_types=include_entity_types,
        include_type_counts=include_type_counts,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    include_all: bool | Unset = False,
    top_values_limit: int | Unset = 10,
    include_property_stats: bool | Unset = True,
    include_properties: bool | Unset = True,
    property_key: None | str | Unset = UNSET,
    include_entity_types: bool | Unset = True,
    include_type_counts: bool | Unset = True,
    project_id: None | str | Unset = UNSET,
) -> Any | EntityFacets | HTTPValidationError | None:
    """Public App Entity Facets

     Filter vocabulary for entity browsing surfaces: entity types with
    counts plus the project's filterable canonical properties with observed
    values. Counts and values cover only records the caller can read and the
    ``aggregate`` operation admits.

    Type counts default to world-only so the type filter matches the world-only
    listing; ``include_all=true`` counts every stratum.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        include_all (bool | Unset):  Default: False.
        top_values_limit (int | Unset):  Default: 10.
        include_property_stats (bool | Unset):  Default: True.
        include_properties (bool | Unset): Include property metadata; false returns only type
            counts and data age. Default: True.
        property_key (None | str | Unset):
        include_entity_types (bool | Unset):  Default: True.
        include_type_counts (bool | Unset): False discovers readable type names without counting
            all records; count and latest_at are null. Default: True.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EntityFacets | HTTPValidationError
    """

    return sync_detailed(
        token=token,
        client=client,
        include_all=include_all,
        top_values_limit=top_values_limit,
        include_property_stats=include_property_stats,
        include_properties=include_properties,
        property_key=property_key,
        include_entity_types=include_entity_types,
        include_type_counts=include_type_counts,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    include_all: bool | Unset = False,
    top_values_limit: int | Unset = 10,
    include_property_stats: bool | Unset = True,
    include_properties: bool | Unset = True,
    property_key: None | str | Unset = UNSET,
    include_entity_types: bool | Unset = True,
    include_type_counts: bool | Unset = True,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | EntityFacets | HTTPValidationError]:
    """Public App Entity Facets

     Filter vocabulary for entity browsing surfaces: entity types with
    counts plus the project's filterable canonical properties with observed
    values. Counts and values cover only records the caller can read and the
    ``aggregate`` operation admits.

    Type counts default to world-only so the type filter matches the world-only
    listing; ``include_all=true`` counts every stratum.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        include_all (bool | Unset):  Default: False.
        top_values_limit (int | Unset):  Default: 10.
        include_property_stats (bool | Unset):  Default: True.
        include_properties (bool | Unset): Include property metadata; false returns only type
            counts and data age. Default: True.
        property_key (None | str | Unset):
        include_entity_types (bool | Unset):  Default: True.
        include_type_counts (bool | Unset): False discovers readable type names without counting
            all records; count and latest_at are null. Default: True.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EntityFacets | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        include_all=include_all,
        top_values_limit=top_values_limit,
        include_property_stats=include_property_stats,
        include_properties=include_properties,
        property_key=property_key,
        include_entity_types=include_entity_types,
        include_type_counts=include_type_counts,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    include_all: bool | Unset = False,
    top_values_limit: int | Unset = 10,
    include_property_stats: bool | Unset = True,
    include_properties: bool | Unset = True,
    property_key: None | str | Unset = UNSET,
    include_entity_types: bool | Unset = True,
    include_type_counts: bool | Unset = True,
    project_id: None | str | Unset = UNSET,
) -> Any | EntityFacets | HTTPValidationError | None:
    """Public App Entity Facets

     Filter vocabulary for entity browsing surfaces: entity types with
    counts plus the project's filterable canonical properties with observed
    values. Counts and values cover only records the caller can read and the
    ``aggregate`` operation admits.

    Type counts default to world-only so the type filter matches the world-only
    listing; ``include_all=true`` counts every stratum.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        include_all (bool | Unset):  Default: False.
        top_values_limit (int | Unset):  Default: 10.
        include_property_stats (bool | Unset):  Default: True.
        include_properties (bool | Unset): Include property metadata; false returns only type
            counts and data age. Default: True.
        property_key (None | str | Unset):
        include_entity_types (bool | Unset):  Default: True.
        include_type_counts (bool | Unset): False discovers readable type names without counting
            all records; count and latest_at are null. Default: True.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EntityFacets | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            token=token,
            client=client,
            include_all=include_all,
            top_values_limit=top_values_limit,
            include_property_stats=include_property_stats,
            include_properties=include_properties,
            property_key=property_key,
            include_entity_types=include_entity_types,
            include_type_counts=include_type_counts,
            project_id=project_id,
        )
    ).parsed
