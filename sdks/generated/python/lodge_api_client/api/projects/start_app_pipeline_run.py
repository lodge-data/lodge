from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.app_pipeline_run_read import AppPipelineRunRead
from ...models.http_validation_error import HTTPValidationError
from ...models.trigger_run_start_request import TriggerRunStartRequest
from ...types import Response


def _get_kwargs(
    project_id: UUID,
    definition_id: UUID,
    trigger_key: str,
    *,
    body: TriggerRunStartRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/pipeline-triggers/{definition_id}/{trigger_key}/runs".format(
            project_id=quote(str(project_id), safe=""),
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
) -> AppPipelineRunRead | HTTPValidationError | None:
    if response.status_code == 202:
        response_202 = AppPipelineRunRead.from_dict(response.json())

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
) -> Response[AppPipelineRunRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    definition_id: UUID,
    trigger_key: str,
    *,
    client: AuthenticatedClient,
    body: TriggerRunStartRequest,
) -> Response[AppPipelineRunRead | HTTPValidationError]:
    """Start App Pipeline Run

    Args:
        project_id (UUID):
        definition_id (UUID):
        trigger_key (str):
        body (TriggerRunStartRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppPipelineRunRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        definition_id=definition_id,
        trigger_key=trigger_key,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    definition_id: UUID,
    trigger_key: str,
    *,
    client: AuthenticatedClient,
    body: TriggerRunStartRequest,
) -> AppPipelineRunRead | HTTPValidationError | None:
    """Start App Pipeline Run

    Args:
        project_id (UUID):
        definition_id (UUID):
        trigger_key (str):
        body (TriggerRunStartRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppPipelineRunRead | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        definition_id=definition_id,
        trigger_key=trigger_key,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    definition_id: UUID,
    trigger_key: str,
    *,
    client: AuthenticatedClient,
    body: TriggerRunStartRequest,
) -> Response[AppPipelineRunRead | HTTPValidationError]:
    """Start App Pipeline Run

    Args:
        project_id (UUID):
        definition_id (UUID):
        trigger_key (str):
        body (TriggerRunStartRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppPipelineRunRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        definition_id=definition_id,
        trigger_key=trigger_key,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    definition_id: UUID,
    trigger_key: str,
    *,
    client: AuthenticatedClient,
    body: TriggerRunStartRequest,
) -> AppPipelineRunRead | HTTPValidationError | None:
    """Start App Pipeline Run

    Args:
        project_id (UUID):
        definition_id (UUID):
        trigger_key (str):
        body (TriggerRunStartRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppPipelineRunRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            definition_id=definition_id,
            trigger_key=trigger_key,
            client=client,
            body=body,
        )
    ).parsed
