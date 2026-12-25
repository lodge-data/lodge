from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.direct_observation_batch import DirectObservationBatch
from ...models.http_validation_error import HTTPValidationError
from ...models.timeseries_observations_inserted import TimeseriesObservationsInserted
from ...types import Response


def _get_kwargs(
    entity_id: UUID,
    property_name: str,
    *,
    body: DirectObservationBatch,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/entities/{entity_id}/timeseries/{property_name}/observations".format(
            entity_id=quote(str(entity_id), safe=""),
            property_name=quote(str(property_name), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TimeseriesObservationsInserted | None:
    if response.status_code == 201:
        response_201 = TimeseriesObservationsInserted.from_dict(response.json())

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
) -> Response[HTTPValidationError | TimeseriesObservationsInserted]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: DirectObservationBatch,
) -> Response[HTTPValidationError | TimeseriesObservationsInserted]:
    """Insert Entity Timeseries Observations

     Append sparse native observations without creating a DataTable.

    An entity the caller may not read answers 404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        property_name (str):
        body (DirectObservationBatch):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TimeseriesObservationsInserted]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        property_name=property_name,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: DirectObservationBatch,
) -> HTTPValidationError | TimeseriesObservationsInserted | None:
    """Insert Entity Timeseries Observations

     Append sparse native observations without creating a DataTable.

    An entity the caller may not read answers 404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        property_name (str):
        body (DirectObservationBatch):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TimeseriesObservationsInserted
    """

    return sync_detailed(
        entity_id=entity_id,
        property_name=property_name,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: DirectObservationBatch,
) -> Response[HTTPValidationError | TimeseriesObservationsInserted]:
    """Insert Entity Timeseries Observations

     Append sparse native observations without creating a DataTable.

    An entity the caller may not read answers 404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        property_name (str):
        body (DirectObservationBatch):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TimeseriesObservationsInserted]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        property_name=property_name,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: DirectObservationBatch,
) -> HTTPValidationError | TimeseriesObservationsInserted | None:
    """Insert Entity Timeseries Observations

     Append sparse native observations without creating a DataTable.

    An entity the caller may not read answers 404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        property_name (str):
        body (DirectObservationBatch):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TimeseriesObservationsInserted
    """

    return (
        await asyncio_detailed(
            entity_id=entity_id,
            property_name=property_name,
            client=client,
            body=body,
        )
    ).parsed
