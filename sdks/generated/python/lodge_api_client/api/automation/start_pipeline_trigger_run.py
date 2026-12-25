from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.managed_pipeline_run_read import ManagedPipelineRunRead
from ...models.trigger_run_start_request import TriggerRunStartRequest
from ...types import UNSET, Response, Unset


def _get_kwargs(
    definition_id: UUID,
    trigger_key: str,
    *,
    body: TriggerRunStartRequest,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_branch_id, Unset):
        headers["X-Lodge-Branch-Id"] = x_lodge_branch_id

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/pipelines/definitions/{definition_id}/triggers/{trigger_key}/runs".format(
            definition_id=quote(str(definition_id), safe=""),
            trigger_key=quote(str(trigger_key), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | ManagedPipelineRunRead | None:
    if response.status_code == 202:
        response_202 = ManagedPipelineRunRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | ManagedPipelineRunRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    definition_id: UUID,
    trigger_key: str,
    *,
    client: AuthenticatedClient,
    body: TriggerRunStartRequest,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | ManagedPipelineRunRead]:
    """Start Trigger Run

     Start a live run of a webhook trigger, exactly as a signed event would.

    Args:
        definition_id (UUID):
        trigger_key (str):
        x_lodge_branch_id (None | Unset | UUID):
        body (TriggerRunStartRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ManagedPipelineRunRead]
    """

    kwargs = _get_kwargs(
        definition_id=definition_id,
        trigger_key=trigger_key,
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    definition_id: UUID,
    trigger_key: str,
    *,
    client: AuthenticatedClient,
    body: TriggerRunStartRequest,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | ManagedPipelineRunRead | None:
    """Start Trigger Run

     Start a live run of a webhook trigger, exactly as a signed event would.

    Args:
        definition_id (UUID):
        trigger_key (str):
        x_lodge_branch_id (None | Unset | UUID):
        body (TriggerRunStartRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ManagedPipelineRunRead
    """

    return sync_detailed(
        definition_id=definition_id,
        trigger_key=trigger_key,
        client=client,
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    ).parsed


async def asyncio_detailed(
    definition_id: UUID,
    trigger_key: str,
    *,
    client: AuthenticatedClient,
    body: TriggerRunStartRequest,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | ManagedPipelineRunRead]:
    """Start Trigger Run

     Start a live run of a webhook trigger, exactly as a signed event would.

    Args:
        definition_id (UUID):
        trigger_key (str):
        x_lodge_branch_id (None | Unset | UUID):
        body (TriggerRunStartRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ManagedPipelineRunRead]
    """

    kwargs = _get_kwargs(
        definition_id=definition_id,
        trigger_key=trigger_key,
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    definition_id: UUID,
    trigger_key: str,
    *,
    client: AuthenticatedClient,
    body: TriggerRunStartRequest,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | ManagedPipelineRunRead | None:
    """Start Trigger Run

     Start a live run of a webhook trigger, exactly as a signed event would.

    Args:
        definition_id (UUID):
        trigger_key (str):
        x_lodge_branch_id (None | Unset | UUID):
        body (TriggerRunStartRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ManagedPipelineRunRead
    """

    return (
        await asyncio_detailed(
            definition_id=definition_id,
            trigger_key=trigger_key,
            client=client,
            body=body,
            x_lodge_branch_id=x_lodge_branch_id,
        )
    ).parsed
