from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.managed_pipeline_run_event_read import ManagedPipelineRunEventRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    run_id: UUID,
    *,
    limit: int | Unset = 500,
    before: None | Unset | UUID = UNSET,
    node_key: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["limit"] = limit

    json_before: None | str | Unset
    if isinstance(before, Unset):
        json_before = UNSET
    elif isinstance(before, UUID):
        json_before = str(before)
    else:
        json_before = before
    params["before"] = json_before

    json_node_key: None | str | Unset
    if isinstance(node_key, Unset):
        json_node_key = UNSET
    else:
        json_node_key = node_key
    params["node_key"] = json_node_key

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/admin/pipelines/runs/{run_id}/events".format(
            run_id=quote(str(run_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[ManagedPipelineRunEventRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = ManagedPipelineRunEventRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[ManagedPipelineRunEventRead]]:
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
    limit: int | Unset = 500,
    before: None | Unset | UUID = UNSET,
    node_key: None | str | Unset = UNSET,
) -> Response[HTTPValidationError | list[ManagedPipelineRunEventRead]]:
    """List Pipeline Run Events

     Return a run's newest persisted events, oldest first.

    A long sync writes a progress event every few seconds, so a run can hold
    far more events than one page. The page is the newest ``limit`` events
    (max 2000), so the log always reaches the run's current state. Pass the
    oldest returned event's id as ``before`` to read the page before it, and
    ``node_key`` to read one step's events.

    Args:
        run_id (UUID):
        limit (int | Unset):  Default: 500.
        before (None | Unset | UUID): Return the events just before this event id, to page back
            through a run.
        node_key (None | str | Unset): Only return events for this step, so a busy step cannot
            crowd another off the page.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ManagedPipelineRunEventRead]]
    """

    kwargs = _get_kwargs(
        run_id=run_id,
        limit=limit,
        before=before,
        node_key=node_key,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 500,
    before: None | Unset | UUID = UNSET,
    node_key: None | str | Unset = UNSET,
) -> HTTPValidationError | list[ManagedPipelineRunEventRead] | None:
    """List Pipeline Run Events

     Return a run's newest persisted events, oldest first.

    A long sync writes a progress event every few seconds, so a run can hold
    far more events than one page. The page is the newest ``limit`` events
    (max 2000), so the log always reaches the run's current state. Pass the
    oldest returned event's id as ``before`` to read the page before it, and
    ``node_key`` to read one step's events.

    Args:
        run_id (UUID):
        limit (int | Unset):  Default: 500.
        before (None | Unset | UUID): Return the events just before this event id, to page back
            through a run.
        node_key (None | str | Unset): Only return events for this step, so a busy step cannot
            crowd another off the page.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ManagedPipelineRunEventRead]
    """

    return sync_detailed(
        run_id=run_id,
        client=client,
        limit=limit,
        before=before,
        node_key=node_key,
    ).parsed


async def asyncio_detailed(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 500,
    before: None | Unset | UUID = UNSET,
    node_key: None | str | Unset = UNSET,
) -> Response[HTTPValidationError | list[ManagedPipelineRunEventRead]]:
    """List Pipeline Run Events

     Return a run's newest persisted events, oldest first.

    A long sync writes a progress event every few seconds, so a run can hold
    far more events than one page. The page is the newest ``limit`` events
    (max 2000), so the log always reaches the run's current state. Pass the
    oldest returned event's id as ``before`` to read the page before it, and
    ``node_key`` to read one step's events.

    Args:
        run_id (UUID):
        limit (int | Unset):  Default: 500.
        before (None | Unset | UUID): Return the events just before this event id, to page back
            through a run.
        node_key (None | str | Unset): Only return events for this step, so a busy step cannot
            crowd another off the page.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ManagedPipelineRunEventRead]]
    """

    kwargs = _get_kwargs(
        run_id=run_id,
        limit=limit,
        before=before,
        node_key=node_key,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 500,
    before: None | Unset | UUID = UNSET,
    node_key: None | str | Unset = UNSET,
) -> HTTPValidationError | list[ManagedPipelineRunEventRead] | None:
    """List Pipeline Run Events

     Return a run's newest persisted events, oldest first.

    A long sync writes a progress event every few seconds, so a run can hold
    far more events than one page. The page is the newest ``limit`` events
    (max 2000), so the log always reaches the run's current state. Pass the
    oldest returned event's id as ``before`` to read the page before it, and
    ``node_key`` to read one step's events.

    Args:
        run_id (UUID):
        limit (int | Unset):  Default: 500.
        before (None | Unset | UUID): Return the events just before this event id, to page back
            through a run.
        node_key (None | str | Unset): Only return events for this step, so a busy step cannot
            crowd another off the page.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ManagedPipelineRunEventRead]
    """

    return (
        await asyncio_detailed(
            run_id=run_id,
            client=client,
            limit=limit,
            before=before,
            node_key=node_key,
        )
    ).parsed
