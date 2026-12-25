import datetime
from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_relationships_response import EntityRelationshipsResponse
from ...models.entity_tombstone import EntityTombstone
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    entity_id: UUID,
    *,
    project_id: None | Unset | UUID = UNSET,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    limit: int | Unset = 250,
    offset: int | Unset = 0,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    elif isinstance(project_id, UUID):
        json_project_id = str(project_id)
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    json_valid_at: None | str | Unset
    if isinstance(valid_at, Unset):
        json_valid_at = UNSET
    elif isinstance(valid_at, datetime.datetime):
        json_valid_at = valid_at.isoformat()
    else:
        json_valid_at = valid_at
    params["valid_at"] = json_valid_at

    json_valid_from: None | str | Unset
    if isinstance(valid_from, Unset):
        json_valid_from = UNSET
    elif isinstance(valid_from, datetime.datetime):
        json_valid_from = valid_from.isoformat()
    else:
        json_valid_from = valid_from
    params["valid_from"] = json_valid_from

    json_valid_to: None | str | Unset
    if isinstance(valid_to, Unset):
        json_valid_to = UNSET
    elif isinstance(valid_to, datetime.datetime):
        json_valid_to = valid_to.isoformat()
    else:
        json_valid_to = valid_to
    params["valid_to"] = json_valid_to

    json_relationship_type: None | str | Unset
    if isinstance(relationship_type, Unset):
        json_relationship_type = UNSET
    else:
        json_relationship_type = relationship_type
    params["relationship_type"] = json_relationship_type

    params["limit"] = limit

    params["offset"] = offset

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/entities/{entity_id}/relationships".format(
            entity_id=quote(str(entity_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityRelationshipsResponse | EntityTombstone | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityRelationshipsResponse.from_dict(response.json())

        return response_200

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
) -> Response[EntityRelationshipsResponse | EntityTombstone | HTTPValidationError]:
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
    project_id: None | Unset | UUID = UNSET,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    limit: int | Unset = 250,
    offset: int | Unset = 0,
) -> Response[EntityRelationshipsResponse | EntityTombstone | HTTPValidationError]:
    """Get Entity Relationships

     Return a paged relationship view at an instant or overlapping a range.

    A merged-away id is served by its surviving entity: `entity_id` is the
    survivor's, `requested_id` is the id asked for and `redirect` is true. A
    deleted id answers 410 with its tombstone.

    Args:
        entity_id (UUID):
        project_id (None | Unset | UUID):
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        relationship_type (None | str | Unset):
        limit (int | Unset):  Default: 250.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityRelationshipsResponse | EntityTombstone | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        project_id=project_id,
        valid_at=valid_at,
        valid_from=valid_from,
        valid_to=valid_to,
        relationship_type=relationship_type,
        limit=limit,
        offset=offset,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    limit: int | Unset = 250,
    offset: int | Unset = 0,
) -> EntityRelationshipsResponse | EntityTombstone | HTTPValidationError | None:
    """Get Entity Relationships

     Return a paged relationship view at an instant or overlapping a range.

    A merged-away id is served by its surviving entity: `entity_id` is the
    survivor's, `requested_id` is the id asked for and `redirect` is true. A
    deleted id answers 410 with its tombstone.

    Args:
        entity_id (UUID):
        project_id (None | Unset | UUID):
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        relationship_type (None | str | Unset):
        limit (int | Unset):  Default: 250.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityRelationshipsResponse | EntityTombstone | HTTPValidationError
    """

    return sync_detailed(
        entity_id=entity_id,
        client=client,
        project_id=project_id,
        valid_at=valid_at,
        valid_from=valid_from,
        valid_to=valid_to,
        relationship_type=relationship_type,
        limit=limit,
        offset=offset,
    ).parsed


async def asyncio_detailed(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    limit: int | Unset = 250,
    offset: int | Unset = 0,
) -> Response[EntityRelationshipsResponse | EntityTombstone | HTTPValidationError]:
    """Get Entity Relationships

     Return a paged relationship view at an instant or overlapping a range.

    A merged-away id is served by its surviving entity: `entity_id` is the
    survivor's, `requested_id` is the id asked for and `redirect` is true. A
    deleted id answers 410 with its tombstone.

    Args:
        entity_id (UUID):
        project_id (None | Unset | UUID):
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        relationship_type (None | str | Unset):
        limit (int | Unset):  Default: 250.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityRelationshipsResponse | EntityTombstone | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        project_id=project_id,
        valid_at=valid_at,
        valid_from=valid_from,
        valid_to=valid_to,
        relationship_type=relationship_type,
        limit=limit,
        offset=offset,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    limit: int | Unset = 250,
    offset: int | Unset = 0,
) -> EntityRelationshipsResponse | EntityTombstone | HTTPValidationError | None:
    """Get Entity Relationships

     Return a paged relationship view at an instant or overlapping a range.

    A merged-away id is served by its surviving entity: `entity_id` is the
    survivor's, `requested_id` is the id asked for and `redirect` is true. A
    deleted id answers 410 with its tombstone.

    Args:
        entity_id (UUID):
        project_id (None | Unset | UUID):
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        relationship_type (None | str | Unset):
        limit (int | Unset):  Default: 250.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityRelationshipsResponse | EntityTombstone | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            entity_id=entity_id,
            client=client,
            project_id=project_id,
            valid_at=valid_at,
            valid_from=valid_from,
            valid_to=valid_to,
            relationship_type=relationship_type,
            limit=limit,
            offset=offset,
        )
    ).parsed
