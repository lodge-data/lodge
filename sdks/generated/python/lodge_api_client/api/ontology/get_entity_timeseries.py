import datetime
from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.get_entity_timeseries_granularity import GetEntityTimeseriesGranularity
from ...models.http_validation_error import HTTPValidationError
from ...models.time_series_response import TimeSeriesResponse
from ...types import UNSET, Response, Unset


def _get_kwargs(
    entity_id: UUID,
    property_name: str,
    *,
    project_id: None | Unset | UUID = UNSET,
    start: datetime.datetime,
    end: datetime.datetime,
    granularity: GetEntityTimeseriesGranularity | Unset = GetEntityTimeseriesGranularity.RAW,
    limit: int | Unset = 10000,
    source_ref_id: None | Unset | UUID = UNSET,
    materialization_run_id: None | Unset | UUID = UNSET,
    transaction_id: None | Unset | UUID = UNSET,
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

    json_start = start.isoformat()
    params["start"] = json_start

    json_end = end.isoformat()
    params["end"] = json_end

    json_granularity: str | Unset = UNSET
    if not isinstance(granularity, Unset):
        json_granularity = granularity.value

    params["granularity"] = json_granularity

    params["limit"] = limit

    json_source_ref_id: None | str | Unset
    if isinstance(source_ref_id, Unset):
        json_source_ref_id = UNSET
    elif isinstance(source_ref_id, UUID):
        json_source_ref_id = str(source_ref_id)
    else:
        json_source_ref_id = source_ref_id
    params["source_ref_id"] = json_source_ref_id

    json_materialization_run_id: None | str | Unset
    if isinstance(materialization_run_id, Unset):
        json_materialization_run_id = UNSET
    elif isinstance(materialization_run_id, UUID):
        json_materialization_run_id = str(materialization_run_id)
    else:
        json_materialization_run_id = materialization_run_id
    params["materialization_run_id"] = json_materialization_run_id

    json_transaction_id: None | str | Unset
    if isinstance(transaction_id, Unset):
        json_transaction_id = UNSET
    elif isinstance(transaction_id, UUID):
        json_transaction_id = str(transaction_id)
    else:
        json_transaction_id = transaction_id
    params["transaction_id"] = json_transaction_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/entities/{entity_id}/timeseries/{property_name}".format(
            entity_id=quote(str(entity_id), safe=""),
            property_name=quote(str(property_name), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TimeSeriesResponse | None:
    if response.status_code == 200:
        response_200 = TimeSeriesResponse.from_dict(response.json())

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
) -> Response[HTTPValidationError | TimeSeriesResponse]:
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
    project_id: None | Unset | UUID = UNSET,
    start: datetime.datetime,
    end: datetime.datetime,
    granularity: GetEntityTimeseriesGranularity | Unset = GetEntityTimeseriesGranularity.RAW,
    limit: int | Unset = 10000,
    source_ref_id: None | Unset | UUID = UNSET,
    materialization_run_id: None | Unset | UUID = UNSET,
    transaction_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | TimeSeriesResponse]:
    """Get Entity Timeseries

    Args:
        entity_id (UUID):
        property_name (str):
        project_id (None | Unset | UUID):
        start (datetime.datetime): Inclusive start (ISO 8601).
        end (datetime.datetime): Inclusive end (ISO 8601).
        granularity (GetEntityTimeseriesGranularity | Unset):  Default:
            GetEntityTimeseriesGranularity.RAW.
        limit (int | Unset):  Default: 10000.
        source_ref_id (None | Unset | UUID):
        materialization_run_id (None | Unset | UUID):
        transaction_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TimeSeriesResponse]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        property_name=property_name,
        project_id=project_id,
        start=start,
        end=end,
        granularity=granularity,
        limit=limit,
        source_ref_id=source_ref_id,
        materialization_run_id=materialization_run_id,
        transaction_id=transaction_id,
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
    project_id: None | Unset | UUID = UNSET,
    start: datetime.datetime,
    end: datetime.datetime,
    granularity: GetEntityTimeseriesGranularity | Unset = GetEntityTimeseriesGranularity.RAW,
    limit: int | Unset = 10000,
    source_ref_id: None | Unset | UUID = UNSET,
    materialization_run_id: None | Unset | UUID = UNSET,
    transaction_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | TimeSeriesResponse | None:
    """Get Entity Timeseries

    Args:
        entity_id (UUID):
        property_name (str):
        project_id (None | Unset | UUID):
        start (datetime.datetime): Inclusive start (ISO 8601).
        end (datetime.datetime): Inclusive end (ISO 8601).
        granularity (GetEntityTimeseriesGranularity | Unset):  Default:
            GetEntityTimeseriesGranularity.RAW.
        limit (int | Unset):  Default: 10000.
        source_ref_id (None | Unset | UUID):
        materialization_run_id (None | Unset | UUID):
        transaction_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TimeSeriesResponse
    """

    return sync_detailed(
        entity_id=entity_id,
        property_name=property_name,
        client=client,
        project_id=project_id,
        start=start,
        end=end,
        granularity=granularity,
        limit=limit,
        source_ref_id=source_ref_id,
        materialization_run_id=materialization_run_id,
        transaction_id=transaction_id,
    ).parsed


async def asyncio_detailed(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    start: datetime.datetime,
    end: datetime.datetime,
    granularity: GetEntityTimeseriesGranularity | Unset = GetEntityTimeseriesGranularity.RAW,
    limit: int | Unset = 10000,
    source_ref_id: None | Unset | UUID = UNSET,
    materialization_run_id: None | Unset | UUID = UNSET,
    transaction_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | TimeSeriesResponse]:
    """Get Entity Timeseries

    Args:
        entity_id (UUID):
        property_name (str):
        project_id (None | Unset | UUID):
        start (datetime.datetime): Inclusive start (ISO 8601).
        end (datetime.datetime): Inclusive end (ISO 8601).
        granularity (GetEntityTimeseriesGranularity | Unset):  Default:
            GetEntityTimeseriesGranularity.RAW.
        limit (int | Unset):  Default: 10000.
        source_ref_id (None | Unset | UUID):
        materialization_run_id (None | Unset | UUID):
        transaction_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TimeSeriesResponse]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        property_name=property_name,
        project_id=project_id,
        start=start,
        end=end,
        granularity=granularity,
        limit=limit,
        source_ref_id=source_ref_id,
        materialization_run_id=materialization_run_id,
        transaction_id=transaction_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    start: datetime.datetime,
    end: datetime.datetime,
    granularity: GetEntityTimeseriesGranularity | Unset = GetEntityTimeseriesGranularity.RAW,
    limit: int | Unset = 10000,
    source_ref_id: None | Unset | UUID = UNSET,
    materialization_run_id: None | Unset | UUID = UNSET,
    transaction_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | TimeSeriesResponse | None:
    """Get Entity Timeseries

    Args:
        entity_id (UUID):
        property_name (str):
        project_id (None | Unset | UUID):
        start (datetime.datetime): Inclusive start (ISO 8601).
        end (datetime.datetime): Inclusive end (ISO 8601).
        granularity (GetEntityTimeseriesGranularity | Unset):  Default:
            GetEntityTimeseriesGranularity.RAW.
        limit (int | Unset):  Default: 10000.
        source_ref_id (None | Unset | UUID):
        materialization_run_id (None | Unset | UUID):
        transaction_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TimeSeriesResponse
    """

    return (
        await asyncio_detailed(
            entity_id=entity_id,
            property_name=property_name,
            client=client,
            project_id=project_id,
            start=start,
            end=end,
            granularity=granularity,
            limit=limit,
            source_ref_id=source_ref_id,
            materialization_run_id=materialization_run_id,
            transaction_id=transaction_id,
        )
    ).parsed
