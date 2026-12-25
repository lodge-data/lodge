from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_detail import EntityDetail
from ...models.entity_tombstone import EntityTombstone
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    token: str,
    entity_id: UUID,
    *,
    relationship_limit: int | Unset = 250,
    facet_depth: int | Unset = 12,
    facet_limit: int | Unset = 500,
    resolved_project_id: None | Unset | UUID = UNSET,
    project_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["relationship_limit"] = relationship_limit

    params["facet_depth"] = facet_depth

    params["facet_limit"] = facet_limit

    json_resolved_project_id: None | str | Unset
    if isinstance(resolved_project_id, Unset):
        json_resolved_project_id = UNSET
    elif isinstance(resolved_project_id, UUID):
        json_resolved_project_id = str(resolved_project_id)
    else:
        json_resolved_project_id = resolved_project_id
    params["resolved_project_id"] = json_resolved_project_id

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}/ontology/entities/{entity_id}".format(
            token=quote(str(token), safe=""),
            entity_id=quote(str(entity_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | EntityDetail | EntityTombstone | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityDetail.from_dict(response.json())

        return response_200

    if response.status_code == 401:
        response_401 = cast(Any, None)
        return response_401

    if response.status_code == 410:
        response_410 = EntityTombstone.from_dict(response.json())

        return response_410

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[Any | EntityDetail | EntityTombstone | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    relationship_limit: int | Unset = 250,
    facet_depth: int | Unset = 12,
    facet_limit: int | Unset = 500,
    resolved_project_id: None | Unset | UUID = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | EntityDetail | EntityTombstone | HTTPValidationError]:
    """Public App Get Entity

     Get full entity profile with relationships.

    A merged-away id is served by its surviving entity: `id` is the survivor's,
    `requested_id` is the id asked for and `redirect` is true. A deleted id
    answers 410 with its tombstone (`reason`, `successor_id`, `deleted_at`).

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        relationship_limit (int | Unset):  Default: 250.
        facet_depth (int | Unset):  Default: 12.
        facet_limit (int | Unset):  Default: 500.
        resolved_project_id (None | Unset | UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EntityDetail | EntityTombstone | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_id=entity_id,
        relationship_limit=relationship_limit,
        facet_depth=facet_depth,
        facet_limit=facet_limit,
        resolved_project_id=resolved_project_id,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    relationship_limit: int | Unset = 250,
    facet_depth: int | Unset = 12,
    facet_limit: int | Unset = 500,
    resolved_project_id: None | Unset | UUID = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Any | EntityDetail | EntityTombstone | HTTPValidationError | None:
    """Public App Get Entity

     Get full entity profile with relationships.

    A merged-away id is served by its surviving entity: `id` is the survivor's,
    `requested_id` is the id asked for and `redirect` is true. A deleted id
    answers 410 with its tombstone (`reason`, `successor_id`, `deleted_at`).

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        relationship_limit (int | Unset):  Default: 250.
        facet_depth (int | Unset):  Default: 12.
        facet_limit (int | Unset):  Default: 500.
        resolved_project_id (None | Unset | UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EntityDetail | EntityTombstone | HTTPValidationError
    """

    return sync_detailed(
        token=token,
        entity_id=entity_id,
        client=client,
        relationship_limit=relationship_limit,
        facet_depth=facet_depth,
        facet_limit=facet_limit,
        resolved_project_id=resolved_project_id,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    relationship_limit: int | Unset = 250,
    facet_depth: int | Unset = 12,
    facet_limit: int | Unset = 500,
    resolved_project_id: None | Unset | UUID = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | EntityDetail | EntityTombstone | HTTPValidationError]:
    """Public App Get Entity

     Get full entity profile with relationships.

    A merged-away id is served by its surviving entity: `id` is the survivor's,
    `requested_id` is the id asked for and `redirect` is true. A deleted id
    answers 410 with its tombstone (`reason`, `successor_id`, `deleted_at`).

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        relationship_limit (int | Unset):  Default: 250.
        facet_depth (int | Unset):  Default: 12.
        facet_limit (int | Unset):  Default: 500.
        resolved_project_id (None | Unset | UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EntityDetail | EntityTombstone | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_id=entity_id,
        relationship_limit=relationship_limit,
        facet_depth=facet_depth,
        facet_limit=facet_limit,
        resolved_project_id=resolved_project_id,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    relationship_limit: int | Unset = 250,
    facet_depth: int | Unset = 12,
    facet_limit: int | Unset = 500,
    resolved_project_id: None | Unset | UUID = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Any | EntityDetail | EntityTombstone | HTTPValidationError | None:
    """Public App Get Entity

     Get full entity profile with relationships.

    A merged-away id is served by its surviving entity: `id` is the survivor's,
    `requested_id` is the id asked for and `redirect` is true. A deleted id
    answers 410 with its tombstone (`reason`, `successor_id`, `deleted_at`).

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        relationship_limit (int | Unset):  Default: 250.
        facet_depth (int | Unset):  Default: 12.
        facet_limit (int | Unset):  Default: 500.
        resolved_project_id (None | Unset | UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EntityDetail | EntityTombstone | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            token=token,
            entity_id=entity_id,
            client=client,
            relationship_limit=relationship_limit,
            facet_depth=facet_depth,
            facet_limit=facet_limit,
            resolved_project_id=resolved_project_id,
            project_id=project_id,
        )
    ).parsed
