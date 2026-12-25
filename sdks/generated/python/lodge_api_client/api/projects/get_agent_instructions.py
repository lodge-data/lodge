from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.agent_instructions_read import AgentInstructionsRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    topic: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_topic: None | str | Unset
    if isinstance(topic, Unset):
        json_topic = UNSET
    else:
        json_topic = topic
    params["topic"] = json_topic

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/agent-instructions",
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AgentInstructionsRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = AgentInstructionsRead.from_dict(response.json())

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
) -> Response[AgentInstructionsRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    topic: None | str | Unset = UNSET,
) -> Response[AgentInstructionsRead | HTTPValidationError]:
    """Read Lodge's canonical operating instructions for coding agents and the CLI

    Args:
        topic (None | str | Unset): Optional focused topic (for example 'apps', 'ontology',
            'branches', 'access', 'library', 'platform', 'ui', 'learn'). Omit for the default guide.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AgentInstructionsRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        topic=topic,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    topic: None | str | Unset = UNSET,
) -> AgentInstructionsRead | HTTPValidationError | None:
    """Read Lodge's canonical operating instructions for coding agents and the CLI

    Args:
        topic (None | str | Unset): Optional focused topic (for example 'apps', 'ontology',
            'branches', 'access', 'library', 'platform', 'ui', 'learn'). Omit for the default guide.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AgentInstructionsRead | HTTPValidationError
    """

    return sync_detailed(
        client=client,
        topic=topic,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    topic: None | str | Unset = UNSET,
) -> Response[AgentInstructionsRead | HTTPValidationError]:
    """Read Lodge's canonical operating instructions for coding agents and the CLI

    Args:
        topic (None | str | Unset): Optional focused topic (for example 'apps', 'ontology',
            'branches', 'access', 'library', 'platform', 'ui', 'learn'). Omit for the default guide.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AgentInstructionsRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        topic=topic,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    topic: None | str | Unset = UNSET,
) -> AgentInstructionsRead | HTTPValidationError | None:
    """Read Lodge's canonical operating instructions for coding agents and the CLI

    Args:
        topic (None | str | Unset): Optional focused topic (for example 'apps', 'ontology',
            'branches', 'access', 'library', 'platform', 'ui', 'learn'). Omit for the default guide.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AgentInstructionsRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            client=client,
            topic=topic,
        )
    ).parsed
