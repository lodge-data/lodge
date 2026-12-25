from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.snapshot_batch_request import SnapshotBatchRequest
from ...models.summary_projection_retry_response import SummaryProjectionRetryResponse
from ...models.timeseries_snapshot_batch import TimeseriesSnapshotBatch
from ...types import UNSET, Response


def _get_kwargs(
    *,
    body: SnapshotBatchRequest,
    project_id: UUID,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/entities/timeseries-snapshot/batch",
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | SummaryProjectionRetryResponse | TimeseriesSnapshotBatch | None:
    if response.status_code == 200:
        response_200 = TimeseriesSnapshotBatch.from_dict(response.json())

        return response_200

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if response.status_code == 503:
        response_503 = SummaryProjectionRetryResponse.from_dict(response.json())

        return response_503

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[HTTPValidationError | SummaryProjectionRetryResponse | TimeseriesSnapshotBatch]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: SnapshotBatchRequest,
    project_id: UUID,
) -> Response[HTTPValidationError | SummaryProjectionRetryResponse | TimeseriesSnapshotBatch]:
    """Batch Entity Timeseries Snapshot

     Every visible timeline value of up to 500 entities at one instant.

    Args:
        project_id (UUID):
        body (SnapshotBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SummaryProjectionRetryResponse | TimeseriesSnapshotBatch]
    """

    kwargs = _get_kwargs(
        body=body,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: SnapshotBatchRequest,
    project_id: UUID,
) -> HTTPValidationError | SummaryProjectionRetryResponse | TimeseriesSnapshotBatch | None:
    """Batch Entity Timeseries Snapshot

     Every visible timeline value of up to 500 entities at one instant.

    Args:
        project_id (UUID):
        body (SnapshotBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SummaryProjectionRetryResponse | TimeseriesSnapshotBatch
    """

    return sync_detailed(
        client=client,
        body=body,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: SnapshotBatchRequest,
    project_id: UUID,
) -> Response[HTTPValidationError | SummaryProjectionRetryResponse | TimeseriesSnapshotBatch]:
    """Batch Entity Timeseries Snapshot

     Every visible timeline value of up to 500 entities at one instant.

    Args:
        project_id (UUID):
        body (SnapshotBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SummaryProjectionRetryResponse | TimeseriesSnapshotBatch]
    """

    kwargs = _get_kwargs(
        body=body,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: SnapshotBatchRequest,
    project_id: UUID,
) -> HTTPValidationError | SummaryProjectionRetryResponse | TimeseriesSnapshotBatch | None:
    """Batch Entity Timeseries Snapshot

     Every visible timeline value of up to 500 entities at one instant.

    Args:
        project_id (UUID):
        body (SnapshotBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SummaryProjectionRetryResponse | TimeseriesSnapshotBatch
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            project_id=project_id,
        )
    ).parsed
