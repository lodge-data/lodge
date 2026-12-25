from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.workflow_agent_task_create import WorkflowAgentTaskCreate
from ...models.workflow_agent_task_read import WorkflowAgentTaskRead
from ...types import Response


def _get_kwargs(
    *,
    body: WorkflowAgentTaskCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/pipelines/agent-tasks",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | WorkflowAgentTaskRead | None:
    if response.status_code == 201:
        response_201 = WorkflowAgentTaskRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | WorkflowAgentTaskRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: WorkflowAgentTaskCreate,
) -> Response[HTTPValidationError | WorkflowAgentTaskRead]:
    """Create Agent Task

     Operator-authored agent task: goal in, task out. The agent chat is one
    author of tasks, not the only one.

    Args:
        body (WorkflowAgentTaskCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | WorkflowAgentTaskRead]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: WorkflowAgentTaskCreate,
) -> HTTPValidationError | WorkflowAgentTaskRead | None:
    """Create Agent Task

     Operator-authored agent task: goal in, task out. The agent chat is one
    author of tasks, not the only one.

    Args:
        body (WorkflowAgentTaskCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | WorkflowAgentTaskRead
    """

    return sync_detailed(
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: WorkflowAgentTaskCreate,
) -> Response[HTTPValidationError | WorkflowAgentTaskRead]:
    """Create Agent Task

     Operator-authored agent task: goal in, task out. The agent chat is one
    author of tasks, not the only one.

    Args:
        body (WorkflowAgentTaskCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | WorkflowAgentTaskRead]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: WorkflowAgentTaskCreate,
) -> HTTPValidationError | WorkflowAgentTaskRead | None:
    """Create Agent Task

     Operator-authored agent task: goal in, task out. The agent chat is one
    author of tasks, not the only one.

    Args:
        body (WorkflowAgentTaskCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | WorkflowAgentTaskRead
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
        )
    ).parsed
