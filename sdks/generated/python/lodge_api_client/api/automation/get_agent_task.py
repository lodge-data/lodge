from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.workflow_agent_task_read import WorkflowAgentTaskRead
from ...types import Response


def _get_kwargs(
    agent_task_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/admin/pipelines/agent-tasks/{agent_task_id}".format(
            agent_task_id=quote(str(agent_task_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | WorkflowAgentTaskRead | None:
    if response.status_code == 200:
        response_200 = WorkflowAgentTaskRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | WorkflowAgentTaskRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    agent_task_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | WorkflowAgentTaskRead]:
    """Get Agent Task

     Read one reusable agent task's instructions and contract.

    Args:
        agent_task_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | WorkflowAgentTaskRead]
    """

    kwargs = _get_kwargs(
        agent_task_id=agent_task_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    agent_task_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | WorkflowAgentTaskRead | None:
    """Get Agent Task

     Read one reusable agent task's instructions and contract.

    Args:
        agent_task_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | WorkflowAgentTaskRead
    """

    return sync_detailed(
        agent_task_id=agent_task_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    agent_task_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | WorkflowAgentTaskRead]:
    """Get Agent Task

     Read one reusable agent task's instructions and contract.

    Args:
        agent_task_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | WorkflowAgentTaskRead]
    """

    kwargs = _get_kwargs(
        agent_task_id=agent_task_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    agent_task_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | WorkflowAgentTaskRead | None:
    """Get Agent Task

     Read one reusable agent task's instructions and contract.

    Args:
        agent_task_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | WorkflowAgentTaskRead
    """

    return (
        await asyncio_detailed(
            agent_task_id=agent_task_id,
            client=client,
        )
    ).parsed
