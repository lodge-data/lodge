import datetime
from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.public_app_entity_timeseries_granularity import PublicAppEntityTimeseriesGranularity
from ...models.time_series_response import TimeSeriesResponse
from ...types import UNSET, Response, Unset


def _get_kwargs(
    token: str,
    entity_id: UUID,
    property_name: str,
    *,
    start: datetime.datetime,
    end: datetime.datetime,
    granularity: PublicAppEntityTimeseriesGranularity | Unset = PublicAppEntityTimeseriesGranularity.RAW,
    limit: int | Unset = 10000,
    source_ref_id: None | Unset | UUID = UNSET,
    materialization_run_id: None | Unset | UUID = UNSET,
    transaction_id: None | Unset | UUID = UNSET,
    project_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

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

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}/ontology/entities/{entity_id}/timeseries/{property_name}".format(
            token=quote(str(token), safe=""),
            entity_id=quote(str(entity_id), safe=""),
            property_name=quote(str(property_name), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | HTTPValidationError | TimeSeriesResponse | None:
    if response.status_code == 200:
        response_200 = TimeSeriesResponse.from_dict(response.json())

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
) -> Response[Any | HTTPValidationError | TimeSeriesResponse]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    token: str,
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient | Client,
    start: datetime.datetime,
    end: datetime.datetime,
    granularity: PublicAppEntityTimeseriesGranularity | Unset = PublicAppEntityTimeseriesGranularity.RAW,
    limit: int | Unset = 10000,
    source_ref_id: None | Unset | UUID = UNSET,
    materialization_run_id: None | Unset | UUID = UNSET,
    transaction_id: None | Unset | UUID = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | HTTPValidationError | TimeSeriesResponse]:
    """Public App Entity Timeseries

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        property_name (str):
        start (datetime.datetime): Inclusive start (ISO 8601).
        end (datetime.datetime): Inclusive end (ISO 8601).
        granularity (PublicAppEntityTimeseriesGranularity | Unset):  Default:
            PublicAppEntityTimeseriesGranularity.RAW.
        limit (int | Unset):  Default: 10000.
        source_ref_id (None | Unset | UUID):
        materialization_run_id (None | Unset | UUID):
        transaction_id (None | Unset | UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError | TimeSeriesResponse]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_id=entity_id,
        property_name=property_name,
        start=start,
        end=end,
        granularity=granularity,
        limit=limit,
        source_ref_id=source_ref_id,
        materialization_run_id=materialization_run_id,
        transaction_id=transaction_id,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    token: str,
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient | Client,
    start: datetime.datetime,
    end: datetime.datetime,
    granularity: PublicAppEntityTimeseriesGranularity | Unset = PublicAppEntityTimeseriesGranularity.RAW,
    limit: int | Unset = 10000,
    source_ref_id: None | Unset | UUID = UNSET,
    materialization_run_id: None | Unset | UUID = UNSET,
    transaction_id: None | Unset | UUID = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Any | HTTPValidationError | TimeSeriesResponse | None:
    """Public App Entity Timeseries

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        property_name (str):
        start (datetime.datetime): Inclusive start (ISO 8601).
        end (datetime.datetime): Inclusive end (ISO 8601).
        granularity (PublicAppEntityTimeseriesGranularity | Unset):  Default:
            PublicAppEntityTimeseriesGranularity.RAW.
        limit (int | Unset):  Default: 10000.
        source_ref_id (None | Unset | UUID):
        materialization_run_id (None | Unset | UUID):
        transaction_id (None | Unset | UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError | TimeSeriesResponse
    """

    return sync_detailed(
        token=token,
        entity_id=entity_id,
        property_name=property_name,
        client=client,
        start=start,
        end=end,
        granularity=granularity,
        limit=limit,
        source_ref_id=source_ref_id,
        materialization_run_id=materialization_run_id,
        transaction_id=transaction_id,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    token: str,
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient | Client,
    start: datetime.datetime,
    end: datetime.datetime,
    granularity: PublicAppEntityTimeseriesGranularity | Unset = PublicAppEntityTimeseriesGranularity.RAW,
    limit: int | Unset = 10000,
    source_ref_id: None | Unset | UUID = UNSET,
    materialization_run_id: None | Unset | UUID = UNSET,
    transaction_id: None | Unset | UUID = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | HTTPValidationError | TimeSeriesResponse]:
    """Public App Entity Timeseries

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        property_name (str):
        start (datetime.datetime): Inclusive start (ISO 8601).
        end (datetime.datetime): Inclusive end (ISO 8601).
        granularity (PublicAppEntityTimeseriesGranularity | Unset):  Default:
            PublicAppEntityTimeseriesGranularity.RAW.
        limit (int | Unset):  Default: 10000.
        source_ref_id (None | Unset | UUID):
        materialization_run_id (None | Unset | UUID):
        transaction_id (None | Unset | UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError | TimeSeriesResponse]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_id=entity_id,
        property_name=property_name,
        start=start,
        end=end,
        granularity=granularity,
        limit=limit,
        source_ref_id=source_ref_id,
        materialization_run_id=materialization_run_id,
        transaction_id=transaction_id,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient | Client,
    start: datetime.datetime,
    end: datetime.datetime,
    granularity: PublicAppEntityTimeseriesGranularity | Unset = PublicAppEntityTimeseriesGranularity.RAW,
    limit: int | Unset = 10000,
    source_ref_id: None | Unset | UUID = UNSET,
    materialization_run_id: None | Unset | UUID = UNSET,
    transaction_id: None | Unset | UUID = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Any | HTTPValidationError | TimeSeriesResponse | None:
    """Public App Entity Timeseries

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        property_name (str):
        start (datetime.datetime): Inclusive start (ISO 8601).
        end (datetime.datetime): Inclusive end (ISO 8601).
        granularity (PublicAppEntityTimeseriesGranularity | Unset):  Default:
            PublicAppEntityTimeseriesGranularity.RAW.
        limit (int | Unset):  Default: 10000.
        source_ref_id (None | Unset | UUID):
        materialization_run_id (None | Unset | UUID):
        transaction_id (None | Unset | UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError | TimeSeriesResponse
    """

    return (
        await asyncio_detailed(
            token=token,
            entity_id=entity_id,
            property_name=property_name,
            client=client,
            start=start,
            end=end,
            granularity=granularity,
            limit=limit,
            source_ref_id=source_ref_id,
            materialization_run_id=materialization_run_id,
            transaction_id=transaction_id,
            project_id=project_id,
        )
    ).parsed
