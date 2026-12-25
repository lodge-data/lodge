from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.project_setup_state import ProjectSetupState
from ...models.setup_agent_body import SetupAgentBody
from ...types import Response


def _get_kwargs(
    project_id: UUID,
    *,
    body: SetupAgentBody,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "put",
        "url": "/api/projects/{project_id}/setup/agent".format(
            project_id=quote(str(project_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | ProjectSetupState | None:
    if response.status_code == 200:
        response_200 = ProjectSetupState.from_dict(response.json())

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
) -> Response[HTTPValidationError | ProjectSetupState]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: SetupAgentBody,
) -> Response[HTTPValidationError | ProjectSetupState]:
    """Set Project Setup Agent

     Record the project's preferred AI for the goal. The goal must be set first.

    This is the project's preference only. It does not complete the agent step:
    each person's step is done when they connect an AI of their own.

    Args:
        project_id (UUID):
        body (SetupAgentBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectSetupState]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: SetupAgentBody,
) -> HTTPValidationError | ProjectSetupState | None:
    """Set Project Setup Agent

     Record the project's preferred AI for the goal. The goal must be set first.

    This is the project's preference only. It does not complete the agent step:
    each person's step is done when they connect an AI of their own.

    Args:
        project_id (UUID):
        body (SetupAgentBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectSetupState
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: SetupAgentBody,
) -> Response[HTTPValidationError | ProjectSetupState]:
    """Set Project Setup Agent

     Record the project's preferred AI for the goal. The goal must be set first.

    This is the project's preference only. It does not complete the agent step:
    each person's step is done when they connect an AI of their own.

    Args:
        project_id (UUID):
        body (SetupAgentBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectSetupState]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: SetupAgentBody,
) -> HTTPValidationError | ProjectSetupState | None:
    """Set Project Setup Agent

     Record the project's preferred AI for the goal. The goal must be set first.

    This is the project's preference only. It does not complete the agent step:
    each person's step is done when they connect an AI of their own.

    Args:
        project_id (UUID):
        body (SetupAgentBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectSetupState
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            body=body,
        )
    ).parsed
