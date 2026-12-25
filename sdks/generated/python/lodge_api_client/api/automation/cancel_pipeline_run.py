from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.pipeline_run_cancel_requested import PipelineRunCancelRequested
from ...types import Response


def _get_kwargs(
    run_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/pipelines/runs/{run_id}/cancel".format(
            run_id=quote(str(run_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | PipelineRunCancelRequested | None:
    if response.status_code == 202:
        response_202 = PipelineRunCancelRequested.from_dict(response.json())

        return response_202

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[HTTPValidationError | PipelineRunCancelRequested]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | PipelineRunCancelRequested]:
    """Cancel Pipeline Run

     Request cancellation of a running managed pipeline run.

    Sets ``lodge:pipeline_run_cancel:{run_id}`` in Redis; the execution
    engine reads that flag inside ``advance_pipeline_run`` at each node
    boundary and marks pending/running nodes ``cancelled``. For a
    connector_sync node that has an in-flight ingestion job, the engine
    also sets the underlying job's cancel flag so the live StreamReader
    exits cleanly at its next file boundary (see
    ``backend/core/connectors/runtime/stream_reader.py``).

    Returns 409 for already-terminal runs (cancelling a finished run is
    a no-op), 202 on success. We deliberately do not transition the DB
    row here — the engine owns those writes, and racing with it from
    the API path would risk overwriting a fresh terminal status.

    Args:
        run_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | PipelineRunCancelRequested]
    """

    kwargs = _get_kwargs(
        run_id=run_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | PipelineRunCancelRequested | None:
    """Cancel Pipeline Run

     Request cancellation of a running managed pipeline run.

    Sets ``lodge:pipeline_run_cancel:{run_id}`` in Redis; the execution
    engine reads that flag inside ``advance_pipeline_run`` at each node
    boundary and marks pending/running nodes ``cancelled``. For a
    connector_sync node that has an in-flight ingestion job, the engine
    also sets the underlying job's cancel flag so the live StreamReader
    exits cleanly at its next file boundary (see
    ``backend/core/connectors/runtime/stream_reader.py``).

    Returns 409 for already-terminal runs (cancelling a finished run is
    a no-op), 202 on success. We deliberately do not transition the DB
    row here — the engine owns those writes, and racing with it from
    the API path would risk overwriting a fresh terminal status.

    Args:
        run_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | PipelineRunCancelRequested
    """

    return sync_detailed(
        run_id=run_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | PipelineRunCancelRequested]:
    """Cancel Pipeline Run

     Request cancellation of a running managed pipeline run.

    Sets ``lodge:pipeline_run_cancel:{run_id}`` in Redis; the execution
    engine reads that flag inside ``advance_pipeline_run`` at each node
    boundary and marks pending/running nodes ``cancelled``. For a
    connector_sync node that has an in-flight ingestion job, the engine
    also sets the underlying job's cancel flag so the live StreamReader
    exits cleanly at its next file boundary (see
    ``backend/core/connectors/runtime/stream_reader.py``).

    Returns 409 for already-terminal runs (cancelling a finished run is
    a no-op), 202 on success. We deliberately do not transition the DB
    row here — the engine owns those writes, and racing with it from
    the API path would risk overwriting a fresh terminal status.

    Args:
        run_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | PipelineRunCancelRequested]
    """

    kwargs = _get_kwargs(
        run_id=run_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | PipelineRunCancelRequested | None:
    """Cancel Pipeline Run

     Request cancellation of a running managed pipeline run.

    Sets ``lodge:pipeline_run_cancel:{run_id}`` in Redis; the execution
    engine reads that flag inside ``advance_pipeline_run`` at each node
    boundary and marks pending/running nodes ``cancelled``. For a
    connector_sync node that has an in-flight ingestion job, the engine
    also sets the underlying job's cancel flag so the live StreamReader
    exits cleanly at its next file boundary (see
    ``backend/core/connectors/runtime/stream_reader.py``).

    Returns 409 for already-terminal runs (cancelling a finished run is
    a no-op), 202 on success. We deliberately do not transition the DB
    row here — the engine owns those writes, and racing with it from
    the API path would risk overwriting a fresh terminal status.

    Args:
        run_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | PipelineRunCancelRequested
    """

    return (
        await asyncio_detailed(
            run_id=run_id,
            client=client,
        )
    ).parsed
