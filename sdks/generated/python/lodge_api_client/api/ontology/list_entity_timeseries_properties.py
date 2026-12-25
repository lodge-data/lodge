from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.time_series_property_summary import TimeSeriesPropertySummary
from ...types import UNSET, Response, Unset


def _get_kwargs(
    entity_id: UUID,
    *,
    project_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    elif isinstance(project_id, UUID):
        json_project_id = str(project_id)
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/entities/{entity_id}/timeseries".format(
            entity_id=quote(str(entity_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[TimeSeriesPropertySummary] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = TimeSeriesPropertySummary.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[TimeSeriesPropertySummary]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[TimeSeriesPropertySummary]]:
    """List Entity Timeseries Properties

     Which properties on this entity are timelines.

    Reading a series requires knowing its name, so without this the UI had
    no way to discover that an entity HAS timelines at all.

    Args:
        entity_id (UUID):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[TimeSeriesPropertySummary]]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[TimeSeriesPropertySummary] | None:
    """List Entity Timeseries Properties

     Which properties on this entity are timelines.

    Reading a series requires knowing its name, so without this the UI had
    no way to discover that an entity HAS timelines at all.

    Args:
        entity_id (UUID):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[TimeSeriesPropertySummary]
    """

    return sync_detailed(
        entity_id=entity_id,
        client=client,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[TimeSeriesPropertySummary]]:
    """List Entity Timeseries Properties

     Which properties on this entity are timelines.

    Reading a series requires knowing its name, so without this the UI had
    no way to discover that an entity HAS timelines at all.

    Args:
        entity_id (UUID):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[TimeSeriesPropertySummary]]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[TimeSeriesPropertySummary] | None:
    """List Entity Timeseries Properties

     Which properties on this entity are timelines.

    Reading a series requires knowing its name, so without this the UI had
    no way to discover that an entity HAS timelines at all.

    Args:
        entity_id (UUID):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[TimeSeriesPropertySummary]
    """

    return (
        await asyncio_detailed(
            entity_id=entity_id,
            client=client,
            project_id=project_id,
        )
    ).parsed
