from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response


def _get_kwargs(
    entity_id: UUID,
    *,
    project_id: UUID,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "delete",
        "url": "/api/ontology/entities/{entity_id}".format(
            entity_id=quote(str(entity_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | HTTPValidationError | None:
    if response.status_code == 204:
        response_204 = cast(Any, None)
        return response_204

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[Any | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: UUID,
) -> Response[Any | HTTPValidationError]:
    """Delete Entity

     Remove an entity by archiving it; restore undoes it.

    Default reads stop returning the entity. Its relationships, evidence and
    history are kept. Repeating the call is a no-op. On a branch (X-Lodge-Branch-Id)
    a Main entity is archived only in the branch until it merges. An entity the
    caller may not read answers 404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        project_id (UUID): Project the entity belongs to.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: UUID,
) -> Any | HTTPValidationError | None:
    """Delete Entity

     Remove an entity by archiving it; restore undoes it.

    Default reads stop returning the entity. Its relationships, evidence and
    history are kept. Repeating the call is a no-op. On a branch (X-Lodge-Branch-Id)
    a Main entity is archived only in the branch until it merges. An entity the
    caller may not read answers 404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        project_id (UUID): Project the entity belongs to.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError
    """

    return sync_detailed(
        entity_id=entity_id,
        client=client,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: UUID,
) -> Response[Any | HTTPValidationError]:
    """Delete Entity

     Remove an entity by archiving it; restore undoes it.

    Default reads stop returning the entity. Its relationships, evidence and
    history are kept. Repeating the call is a no-op. On a branch (X-Lodge-Branch-Id)
    a Main entity is archived only in the branch until it merges. An entity the
    caller may not read answers 404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        project_id (UUID): Project the entity belongs to.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: UUID,
) -> Any | HTTPValidationError | None:
    """Delete Entity

     Remove an entity by archiving it; restore undoes it.

    Default reads stop returning the entity. Its relationships, evidence and
    history are kept. Repeating the call is a no-op. On a branch (X-Lodge-Branch-Id)
    a Main entity is archived only in the branch until it merges. An entity the
    caller may not read answers 404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        project_id (UUID): Project the entity belongs to.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            entity_id=entity_id,
            client=client,
            project_id=project_id,
        )
    ).parsed
