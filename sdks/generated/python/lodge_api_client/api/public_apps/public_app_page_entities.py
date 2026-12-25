import datetime
from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_page import EntityPage
from ...models.http_validation_error import HTTPValidationError
from ...models.public_app_page_entities_relationship_direction import PublicAppPageEntitiesRelationshipDirection
from ...models.public_app_page_entities_view import PublicAppPageEntitiesView
from ...types import UNSET, Response, Unset


def _get_kwargs(
    token: str,
    *,
    entity_type: None | str | Unset = UNSET,
    source_document_id: None | Unset | UUID = UNSET,
    prop: list[str] | Unset = UNSET,
    order_by: None | str | Unset = UNSET,
    fields: list[str] | Unset = UNSET,
    snapshot_fields: list[str] | None | Unset = UNSET,
    limit: int | Unset = 50,
    cursor: None | str | Unset = UNSET,
    offset: int | Unset = 0,
    include_all: bool | Unset = False,
    include_total: bool | Unset = False,
    view: PublicAppPageEntitiesView | Unset = PublicAppPageEntitiesView.FULL,
    search: None | str | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    relationship_direction: PublicAppPageEntitiesRelationshipDirection
    | Unset = PublicAppPageEntitiesRelationshipDirection.OUTGOING,
    related_entity_type: None | str | Unset = UNSET,
    related_prop: list[str] | None | Unset = UNSET,
    snapshot_as_of: datetime.datetime | None | Unset = UNSET,
    relationship_limit: int | Unset = 0,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    project_id: None | str | Unset = UNSET,
    q: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_entity_type: None | str | Unset
    if isinstance(entity_type, Unset):
        json_entity_type = UNSET
    else:
        json_entity_type = entity_type
    params["entity_type"] = json_entity_type

    json_source_document_id: None | str | Unset
    if isinstance(source_document_id, Unset):
        json_source_document_id = UNSET
    elif isinstance(source_document_id, UUID):
        json_source_document_id = str(source_document_id)
    else:
        json_source_document_id = source_document_id
    params["source_document_id"] = json_source_document_id

    json_prop: list[str] | Unset = UNSET
    if not isinstance(prop, Unset):
        json_prop = prop

    params["prop"] = json_prop

    json_order_by: None | str | Unset
    if isinstance(order_by, Unset):
        json_order_by = UNSET
    else:
        json_order_by = order_by
    params["order_by"] = json_order_by

    json_fields: list[str] | Unset = UNSET
    if not isinstance(fields, Unset):
        json_fields = fields

    params["fields"] = json_fields

    json_snapshot_fields: list[str] | None | Unset
    if isinstance(snapshot_fields, Unset):
        json_snapshot_fields = UNSET
    elif isinstance(snapshot_fields, list):
        json_snapshot_fields = snapshot_fields

    else:
        json_snapshot_fields = snapshot_fields
    params["snapshot_fields"] = json_snapshot_fields

    params["limit"] = limit

    json_cursor: None | str | Unset
    if isinstance(cursor, Unset):
        json_cursor = UNSET
    else:
        json_cursor = cursor
    params["cursor"] = json_cursor

    params["offset"] = offset

    params["include_all"] = include_all

    params["include_total"] = include_total

    json_view: str | Unset = UNSET
    if not isinstance(view, Unset):
        json_view = view.value

    params["view"] = json_view

    json_search: None | str | Unset
    if isinstance(search, Unset):
        json_search = UNSET
    else:
        json_search = search
    params["search"] = json_search

    json_relationship_type: None | str | Unset
    if isinstance(relationship_type, Unset):
        json_relationship_type = UNSET
    else:
        json_relationship_type = relationship_type
    params["relationship_type"] = json_relationship_type

    json_relationship_direction: str | Unset = UNSET
    if not isinstance(relationship_direction, Unset):
        json_relationship_direction = relationship_direction.value

    params["relationship_direction"] = json_relationship_direction

    json_related_entity_type: None | str | Unset
    if isinstance(related_entity_type, Unset):
        json_related_entity_type = UNSET
    else:
        json_related_entity_type = related_entity_type
    params["related_entity_type"] = json_related_entity_type

    json_related_prop: list[str] | None | Unset
    if isinstance(related_prop, Unset):
        json_related_prop = UNSET
    elif isinstance(related_prop, list):
        json_related_prop = related_prop

    else:
        json_related_prop = related_prop
    params["related_prop"] = json_related_prop

    json_snapshot_as_of: None | str | Unset
    if isinstance(snapshot_as_of, Unset):
        json_snapshot_as_of = UNSET
    elif isinstance(snapshot_as_of, datetime.datetime):
        json_snapshot_as_of = snapshot_as_of.isoformat()
    else:
        json_snapshot_as_of = snapshot_as_of
    params["snapshot_as_of"] = json_snapshot_as_of

    params["relationship_limit"] = relationship_limit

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

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    json_q: None | str | Unset
    if isinstance(q, Unset):
        json_q = UNSET
    else:
        json_q = q
    params["q"] = json_q

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}/ontology/entities/page".format(
            token=quote(str(token), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | EntityPage | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityPage.from_dict(response.json())

        return response_200

    if response.status_code == 401:
        response_401 = cast(Any, None)
        return response_401

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[Any | EntityPage | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    entity_type: None | str | Unset = UNSET,
    source_document_id: None | Unset | UUID = UNSET,
    prop: list[str] | Unset = UNSET,
    order_by: None | str | Unset = UNSET,
    fields: list[str] | Unset = UNSET,
    snapshot_fields: list[str] | None | Unset = UNSET,
    limit: int | Unset = 50,
    cursor: None | str | Unset = UNSET,
    offset: int | Unset = 0,
    include_all: bool | Unset = False,
    include_total: bool | Unset = False,
    view: PublicAppPageEntitiesView | Unset = PublicAppPageEntitiesView.FULL,
    search: None | str | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    relationship_direction: PublicAppPageEntitiesRelationshipDirection
    | Unset = PublicAppPageEntitiesRelationshipDirection.OUTGOING,
    related_entity_type: None | str | Unset = UNSET,
    related_prop: list[str] | None | Unset = UNSET,
    snapshot_as_of: datetime.datetime | None | Unset = UNSET,
    relationship_limit: int | Unset = 0,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    project_id: None | str | Unset = UNSET,
    q: None | str | Unset = UNSET,
) -> Response[Any | EntityPage | HTTPValidationError]:
    """Public App Page Entities

     One ordered page of entities with a cursor to the next.

    ``order_by`` is ``key`` or ``key:asc|desc`` over a canonical property, or
    one of ``mention_count``, ``name``, ``updated_at``, ``created_at``.
    ``fields`` projects the full view to those properties; projected reads
    may request up to 10,000 rows, bounded to 250,000 projected cells.
    ``view=summary`` takes precedence over ``fields`` and returns identity-only
    rows.
    ``cursor`` continues after the previous page and cannot be combined with
    ``offset``.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_type (None | str | Unset):
        source_document_id (None | Unset | UUID):
        prop (list[str] | Unset):
        order_by (None | str | Unset):
        fields (list[str] | Unset):
        snapshot_fields (list[str] | None | Unset):
        limit (int | Unset):  Default: 50.
        cursor (None | str | Unset):
        offset (int | Unset):  Default: 0.
        include_all (bool | Unset):  Default: False.
        include_total (bool | Unset):  Default: False.
        view (PublicAppPageEntitiesView | Unset):  Default: PublicAppPageEntitiesView.FULL.
        search (None | str | Unset):
        relationship_type (None | str | Unset):
        relationship_direction (PublicAppPageEntitiesRelationshipDirection | Unset):  Default:
            PublicAppPageEntitiesRelationshipDirection.OUTGOING.
        related_entity_type (None | str | Unset):
        related_prop (list[str] | None | Unset):
        snapshot_as_of (datetime.datetime | None | Unset):
        relationship_limit (int | Unset):  Default: 0.
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.
        q (None | str | Unset): The JSON request body of the equivalent POST, base64url-encoded
            without padding. Encode the body canonically (sorted keys, no whitespace) so equal reads
            share one cache entry.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EntityPage | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_type=entity_type,
        source_document_id=source_document_id,
        prop=prop,
        order_by=order_by,
        fields=fields,
        snapshot_fields=snapshot_fields,
        limit=limit,
        cursor=cursor,
        offset=offset,
        include_all=include_all,
        include_total=include_total,
        view=view,
        search=search,
        relationship_type=relationship_type,
        relationship_direction=relationship_direction,
        related_entity_type=related_entity_type,
        related_prop=related_prop,
        snapshot_as_of=snapshot_as_of,
        relationship_limit=relationship_limit,
        valid_at=valid_at,
        valid_from=valid_from,
        valid_to=valid_to,
        project_id=project_id,
        q=q,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    entity_type: None | str | Unset = UNSET,
    source_document_id: None | Unset | UUID = UNSET,
    prop: list[str] | Unset = UNSET,
    order_by: None | str | Unset = UNSET,
    fields: list[str] | Unset = UNSET,
    snapshot_fields: list[str] | None | Unset = UNSET,
    limit: int | Unset = 50,
    cursor: None | str | Unset = UNSET,
    offset: int | Unset = 0,
    include_all: bool | Unset = False,
    include_total: bool | Unset = False,
    view: PublicAppPageEntitiesView | Unset = PublicAppPageEntitiesView.FULL,
    search: None | str | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    relationship_direction: PublicAppPageEntitiesRelationshipDirection
    | Unset = PublicAppPageEntitiesRelationshipDirection.OUTGOING,
    related_entity_type: None | str | Unset = UNSET,
    related_prop: list[str] | None | Unset = UNSET,
    snapshot_as_of: datetime.datetime | None | Unset = UNSET,
    relationship_limit: int | Unset = 0,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    project_id: None | str | Unset = UNSET,
    q: None | str | Unset = UNSET,
) -> Any | EntityPage | HTTPValidationError | None:
    """Public App Page Entities

     One ordered page of entities with a cursor to the next.

    ``order_by`` is ``key`` or ``key:asc|desc`` over a canonical property, or
    one of ``mention_count``, ``name``, ``updated_at``, ``created_at``.
    ``fields`` projects the full view to those properties; projected reads
    may request up to 10,000 rows, bounded to 250,000 projected cells.
    ``view=summary`` takes precedence over ``fields`` and returns identity-only
    rows.
    ``cursor`` continues after the previous page and cannot be combined with
    ``offset``.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_type (None | str | Unset):
        source_document_id (None | Unset | UUID):
        prop (list[str] | Unset):
        order_by (None | str | Unset):
        fields (list[str] | Unset):
        snapshot_fields (list[str] | None | Unset):
        limit (int | Unset):  Default: 50.
        cursor (None | str | Unset):
        offset (int | Unset):  Default: 0.
        include_all (bool | Unset):  Default: False.
        include_total (bool | Unset):  Default: False.
        view (PublicAppPageEntitiesView | Unset):  Default: PublicAppPageEntitiesView.FULL.
        search (None | str | Unset):
        relationship_type (None | str | Unset):
        relationship_direction (PublicAppPageEntitiesRelationshipDirection | Unset):  Default:
            PublicAppPageEntitiesRelationshipDirection.OUTGOING.
        related_entity_type (None | str | Unset):
        related_prop (list[str] | None | Unset):
        snapshot_as_of (datetime.datetime | None | Unset):
        relationship_limit (int | Unset):  Default: 0.
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.
        q (None | str | Unset): The JSON request body of the equivalent POST, base64url-encoded
            without padding. Encode the body canonically (sorted keys, no whitespace) so equal reads
            share one cache entry.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EntityPage | HTTPValidationError
    """

    return sync_detailed(
        token=token,
        client=client,
        entity_type=entity_type,
        source_document_id=source_document_id,
        prop=prop,
        order_by=order_by,
        fields=fields,
        snapshot_fields=snapshot_fields,
        limit=limit,
        cursor=cursor,
        offset=offset,
        include_all=include_all,
        include_total=include_total,
        view=view,
        search=search,
        relationship_type=relationship_type,
        relationship_direction=relationship_direction,
        related_entity_type=related_entity_type,
        related_prop=related_prop,
        snapshot_as_of=snapshot_as_of,
        relationship_limit=relationship_limit,
        valid_at=valid_at,
        valid_from=valid_from,
        valid_to=valid_to,
        project_id=project_id,
        q=q,
    ).parsed


async def asyncio_detailed(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    entity_type: None | str | Unset = UNSET,
    source_document_id: None | Unset | UUID = UNSET,
    prop: list[str] | Unset = UNSET,
    order_by: None | str | Unset = UNSET,
    fields: list[str] | Unset = UNSET,
    snapshot_fields: list[str] | None | Unset = UNSET,
    limit: int | Unset = 50,
    cursor: None | str | Unset = UNSET,
    offset: int | Unset = 0,
    include_all: bool | Unset = False,
    include_total: bool | Unset = False,
    view: PublicAppPageEntitiesView | Unset = PublicAppPageEntitiesView.FULL,
    search: None | str | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    relationship_direction: PublicAppPageEntitiesRelationshipDirection
    | Unset = PublicAppPageEntitiesRelationshipDirection.OUTGOING,
    related_entity_type: None | str | Unset = UNSET,
    related_prop: list[str] | None | Unset = UNSET,
    snapshot_as_of: datetime.datetime | None | Unset = UNSET,
    relationship_limit: int | Unset = 0,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    project_id: None | str | Unset = UNSET,
    q: None | str | Unset = UNSET,
) -> Response[Any | EntityPage | HTTPValidationError]:
    """Public App Page Entities

     One ordered page of entities with a cursor to the next.

    ``order_by`` is ``key`` or ``key:asc|desc`` over a canonical property, or
    one of ``mention_count``, ``name``, ``updated_at``, ``created_at``.
    ``fields`` projects the full view to those properties; projected reads
    may request up to 10,000 rows, bounded to 250,000 projected cells.
    ``view=summary`` takes precedence over ``fields`` and returns identity-only
    rows.
    ``cursor`` continues after the previous page and cannot be combined with
    ``offset``.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_type (None | str | Unset):
        source_document_id (None | Unset | UUID):
        prop (list[str] | Unset):
        order_by (None | str | Unset):
        fields (list[str] | Unset):
        snapshot_fields (list[str] | None | Unset):
        limit (int | Unset):  Default: 50.
        cursor (None | str | Unset):
        offset (int | Unset):  Default: 0.
        include_all (bool | Unset):  Default: False.
        include_total (bool | Unset):  Default: False.
        view (PublicAppPageEntitiesView | Unset):  Default: PublicAppPageEntitiesView.FULL.
        search (None | str | Unset):
        relationship_type (None | str | Unset):
        relationship_direction (PublicAppPageEntitiesRelationshipDirection | Unset):  Default:
            PublicAppPageEntitiesRelationshipDirection.OUTGOING.
        related_entity_type (None | str | Unset):
        related_prop (list[str] | None | Unset):
        snapshot_as_of (datetime.datetime | None | Unset):
        relationship_limit (int | Unset):  Default: 0.
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.
        q (None | str | Unset): The JSON request body of the equivalent POST, base64url-encoded
            without padding. Encode the body canonically (sorted keys, no whitespace) so equal reads
            share one cache entry.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EntityPage | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_type=entity_type,
        source_document_id=source_document_id,
        prop=prop,
        order_by=order_by,
        fields=fields,
        snapshot_fields=snapshot_fields,
        limit=limit,
        cursor=cursor,
        offset=offset,
        include_all=include_all,
        include_total=include_total,
        view=view,
        search=search,
        relationship_type=relationship_type,
        relationship_direction=relationship_direction,
        related_entity_type=related_entity_type,
        related_prop=related_prop,
        snapshot_as_of=snapshot_as_of,
        relationship_limit=relationship_limit,
        valid_at=valid_at,
        valid_from=valid_from,
        valid_to=valid_to,
        project_id=project_id,
        q=q,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    entity_type: None | str | Unset = UNSET,
    source_document_id: None | Unset | UUID = UNSET,
    prop: list[str] | Unset = UNSET,
    order_by: None | str | Unset = UNSET,
    fields: list[str] | Unset = UNSET,
    snapshot_fields: list[str] | None | Unset = UNSET,
    limit: int | Unset = 50,
    cursor: None | str | Unset = UNSET,
    offset: int | Unset = 0,
    include_all: bool | Unset = False,
    include_total: bool | Unset = False,
    view: PublicAppPageEntitiesView | Unset = PublicAppPageEntitiesView.FULL,
    search: None | str | Unset = UNSET,
    relationship_type: None | str | Unset = UNSET,
    relationship_direction: PublicAppPageEntitiesRelationshipDirection
    | Unset = PublicAppPageEntitiesRelationshipDirection.OUTGOING,
    related_entity_type: None | str | Unset = UNSET,
    related_prop: list[str] | None | Unset = UNSET,
    snapshot_as_of: datetime.datetime | None | Unset = UNSET,
    relationship_limit: int | Unset = 0,
    valid_at: datetime.datetime | None | Unset = UNSET,
    valid_from: datetime.datetime | None | Unset = UNSET,
    valid_to: datetime.datetime | None | Unset = UNSET,
    project_id: None | str | Unset = UNSET,
    q: None | str | Unset = UNSET,
) -> Any | EntityPage | HTTPValidationError | None:
    """Public App Page Entities

     One ordered page of entities with a cursor to the next.

    ``order_by`` is ``key`` or ``key:asc|desc`` over a canonical property, or
    one of ``mention_count``, ``name``, ``updated_at``, ``created_at``.
    ``fields`` projects the full view to those properties; projected reads
    may request up to 10,000 rows, bounded to 250,000 projected cells.
    ``view=summary`` takes precedence over ``fields`` and returns identity-only
    rows.
    ``cursor`` continues after the previous page and cannot be combined with
    ``offset``.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_type (None | str | Unset):
        source_document_id (None | Unset | UUID):
        prop (list[str] | Unset):
        order_by (None | str | Unset):
        fields (list[str] | Unset):
        snapshot_fields (list[str] | None | Unset):
        limit (int | Unset):  Default: 50.
        cursor (None | str | Unset):
        offset (int | Unset):  Default: 0.
        include_all (bool | Unset):  Default: False.
        include_total (bool | Unset):  Default: False.
        view (PublicAppPageEntitiesView | Unset):  Default: PublicAppPageEntitiesView.FULL.
        search (None | str | Unset):
        relationship_type (None | str | Unset):
        relationship_direction (PublicAppPageEntitiesRelationshipDirection | Unset):  Default:
            PublicAppPageEntitiesRelationshipDirection.OUTGOING.
        related_entity_type (None | str | Unset):
        related_prop (list[str] | None | Unset):
        snapshot_as_of (datetime.datetime | None | Unset):
        relationship_limit (int | Unset):  Default: 0.
        valid_at (datetime.datetime | None | Unset):
        valid_from (datetime.datetime | None | Unset):
        valid_to (datetime.datetime | None | Unset):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.
        q (None | str | Unset): The JSON request body of the equivalent POST, base64url-encoded
            without padding. Encode the body canonically (sorted keys, no whitespace) so equal reads
            share one cache entry.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EntityPage | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            token=token,
            client=client,
            entity_type=entity_type,
            source_document_id=source_document_id,
            prop=prop,
            order_by=order_by,
            fields=fields,
            snapshot_fields=snapshot_fields,
            limit=limit,
            cursor=cursor,
            offset=offset,
            include_all=include_all,
            include_total=include_total,
            view=view,
            search=search,
            relationship_type=relationship_type,
            relationship_direction=relationship_direction,
            related_entity_type=related_entity_type,
            related_prop=related_prop,
            snapshot_as_of=snapshot_as_of,
            relationship_limit=relationship_limit,
            valid_at=valid_at,
            valid_from=valid_from,
            valid_to=valid_to,
            project_id=project_id,
            q=q,
        )
    ).parsed
