import datetime
from http import HTTPStatus
from typing import Any, cast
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
    token: str,
    entity_id: UUID,
    *,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    limit: int | Unset = 250,
    offset: int | Unset = 0,
    project_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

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

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}/ontology/entities/{entity_id}/relationships".format(
            token=quote(str(token), safe=""),
            entity_id=quote(str(entity_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | EntityRelationshipsResponse | EntityTombstone | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityRelationshipsResponse.from_dict(response.json())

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
) -> Response[Any | EntityRelationshipsResponse | EntityTombstone | HTTPValidationError]:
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
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    limit: int | Unset = 250,
    offset: int | Unset = 0,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | EntityRelationshipsResponse | EntityTombstone | HTTPValidationError]:
    """Public App Entity Relationships

     Return a paged relationship view at an instant or overlapping a range.

    A merged-away id is served by its surviving entity: `entity_id` is the
    survivor's, `requested_id` is the id asked for and `redirect` is true. A
    deleted id answers 410 with its tombstone.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        relationship_type (None | str | Unset):
        limit (int | Unset):  Default: 250.
        offset (int | Unset):  Default: 0.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EntityRelationshipsResponse | EntityTombstone | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_id=entity_id,
        valid_at=valid_at,
        valid_from=valid_from,
        valid_to=valid_to,
        relationship_type=relationship_type,
        limit=limit,
        offset=offset,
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
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    limit: int | Unset = 250,
    offset: int | Unset = 0,
    project_id: None | str | Unset = UNSET,
) -> Any | EntityRelationshipsResponse | EntityTombstone | HTTPValidationError | None:
    """Public App Entity Relationships

     Return a paged relationship view at an instant or overlapping a range.

    A merged-away id is served by its surviving entity: `entity_id` is the
    survivor's, `requested_id` is the id asked for and `redirect` is true. A
    deleted id answers 410 with its tombstone.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        relationship_type (None | str | Unset):
        limit (int | Unset):  Default: 250.
        offset (int | Unset):  Default: 0.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EntityRelationshipsResponse | EntityTombstone | HTTPValidationError
    """

    return sync_detailed(
        token=token,
        entity_id=entity_id,
        client=client,
        valid_at=valid_at,
        valid_from=valid_from,
        valid_to=valid_to,
        relationship_type=relationship_type,
        limit=limit,
        offset=offset,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    limit: int | Unset = 250,
    offset: int | Unset = 0,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | EntityRelationshipsResponse | EntityTombstone | HTTPValidationError]:
    """Public App Entity Relationships

     Return a paged relationship view at an instant or overlapping a range.

    A merged-away id is served by its surviving entity: `entity_id` is the
    survivor's, `requested_id` is the id asked for and `redirect` is true. A
    deleted id answers 410 with its tombstone.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        relationship_type (None | str | Unset):
        limit (int | Unset):  Default: 250.
        offset (int | Unset):  Default: 0.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EntityRelationshipsResponse | EntityTombstone | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_id=entity_id,
        valid_at=valid_at,
        valid_from=valid_from,
        valid_to=valid_to,
        relationship_type=relationship_type,
        limit=limit,
        offset=offset,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    limit: int | Unset = 250,
    offset: int | Unset = 0,
    project_id: None | str | Unset = UNSET,
) -> Any | EntityRelationshipsResponse | EntityTombstone | HTTPValidationError | None:
    """Public App Entity Relationships

     Return a paged relationship view at an instant or overlapping a range.

    A merged-away id is served by its surviving entity: `entity_id` is the
    survivor's, `requested_id` is the id asked for and `redirect` is true. A
    deleted id answers 410 with its tombstone.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        relationship_type (None | str | Unset):
        limit (int | Unset):  Default: 250.
        offset (int | Unset):  Default: 0.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EntityRelationshipsResponse | EntityTombstone | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            token=token,
            entity_id=entity_id,
            client=client,
            valid_at=valid_at,
            valid_from=valid_from,
            valid_to=valid_to,
            relationship_type=relationship_type,
            limit=limit,
            offset=offset,
            project_id=project_id,
        )
    ).parsed
