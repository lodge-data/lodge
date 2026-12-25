from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.asset_kind import AssetKind
from ...models.freshness import Freshness
from ...models.http_validation_error import HTTPValidationError
from ...models.sort_direction import SortDirection
from ...models.sort_field import SortField
from ...models.workspace_response import WorkspaceResponse
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    kind: list[AssetKind] | None | Unset = UNSET,
    owner_id: None | Unset | UUID = UNSET,
    freshness: Freshness | None | Unset = UNSET,
    quality_status: list[str] | None | Unset = UNSET,
    tag: list[str] | None | Unset = UNSET,
    q: None | str | Unset = UNSET,
    include_archived: bool | Unset = False,
    sort: SortField | Unset = UNSET,
    direction: SortDirection | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    include_total: bool | Unset = True,
    include_facets: bool | Unset = True,
    include_tag_facets: bool | Unset = True,
    include_asset_details: bool | Unset = True,
    include_avatars: bool | Unset = False,
    include_thumbnails: bool | Unset = True,
    include_live: bool | Unset = True,
    live_only: bool | Unset = False,
    tag_facet_limit: int | Unset = 100,
    entity_type: list[str] | None | Unset = UNSET,
    prop: list[str] | None | Unset = UNSET,
    show_all_strata: bool | Unset = False,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_kind: list[str] | None | Unset
    if isinstance(kind, Unset):
        json_kind = UNSET
    elif isinstance(kind, list):
        json_kind = []
        for kind_type_0_item_data in kind:
            kind_type_0_item = kind_type_0_item_data.value
            json_kind.append(kind_type_0_item)

    else:
        json_kind = kind
    params["kind"] = json_kind

    json_owner_id: None | str | Unset
    if isinstance(owner_id, Unset):
        json_owner_id = UNSET
    elif isinstance(owner_id, UUID):
        json_owner_id = str(owner_id)
    else:
        json_owner_id = owner_id
    params["owner_id"] = json_owner_id

    json_freshness: None | str | Unset
    if isinstance(freshness, Unset):
        json_freshness = UNSET
    elif isinstance(freshness, Freshness):
        json_freshness = freshness.value
    else:
        json_freshness = freshness
    params["freshness"] = json_freshness

    json_quality_status: list[str] | None | Unset
    if isinstance(quality_status, Unset):
        json_quality_status = UNSET
    elif isinstance(quality_status, list):
        json_quality_status = quality_status

    else:
        json_quality_status = quality_status
    params["quality_status"] = json_quality_status

    json_tag: list[str] | None | Unset
    if isinstance(tag, Unset):
        json_tag = UNSET
    elif isinstance(tag, list):
        json_tag = tag

    else:
        json_tag = tag
    params["tag"] = json_tag

    json_q: None | str | Unset
    if isinstance(q, Unset):
        json_q = UNSET
    else:
        json_q = q
    params["q"] = json_q

    params["include_archived"] = include_archived

    json_sort: str | Unset = UNSET
    if not isinstance(sort, Unset):
        json_sort = sort.value

    params["sort"] = json_sort

    json_direction: str | Unset = UNSET
    if not isinstance(direction, Unset):
        json_direction = direction.value

    params["direction"] = json_direction

    params["limit"] = limit

    params["offset"] = offset

    params["include_total"] = include_total

    params["include_facets"] = include_facets

    params["include_tag_facets"] = include_tag_facets

    params["include_asset_details"] = include_asset_details

    params["include_avatars"] = include_avatars

    params["include_thumbnails"] = include_thumbnails

    params["include_live"] = include_live

    params["live_only"] = live_only

    params["tag_facet_limit"] = tag_facet_limit

    json_entity_type: list[str] | None | Unset
    if isinstance(entity_type, Unset):
        json_entity_type = UNSET
    elif isinstance(entity_type, list):
        json_entity_type = entity_type

    else:
        json_entity_type = entity_type
    params["entity_type"] = json_entity_type

    json_prop: list[str] | None | Unset
    if isinstance(prop, Unset):
        json_prop = UNSET
    elif isinstance(prop, list):
        json_prop = prop

    else:
        json_prop = prop
    params["prop"] = json_prop

    params["show_all_strata"] = show_all_strata

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/workspace".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | WorkspaceResponse | None:
    if response.status_code == 200:
        response_200 = WorkspaceResponse.from_dict(response.json())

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
) -> Response[HTTPValidationError | WorkspaceResponse]:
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
    kind: list[AssetKind] | None | Unset = UNSET,
    owner_id: None | Unset | UUID = UNSET,
    freshness: Freshness | None | Unset = UNSET,
    quality_status: list[str] | None | Unset = UNSET,
    tag: list[str] | None | Unset = UNSET,
    q: None | str | Unset = UNSET,
    include_archived: bool | Unset = False,
    sort: SortField | Unset = UNSET,
    direction: SortDirection | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    include_total: bool | Unset = True,
    include_facets: bool | Unset = True,
    include_tag_facets: bool | Unset = True,
    include_asset_details: bool | Unset = True,
    include_avatars: bool | Unset = False,
    include_thumbnails: bool | Unset = True,
    include_live: bool | Unset = True,
    live_only: bool | Unset = False,
    tag_facet_limit: int | Unset = 100,
    entity_type: list[str] | None | Unset = UNSET,
    prop: list[str] | None | Unset = UNSET,
    show_all_strata: bool | Unset = False,
) -> Response[HTTPValidationError | WorkspaceResponse]:
    """Get Project Workspace

    Args:
        project_id (UUID):
        kind (list[AssetKind] | None | Unset):
        owner_id (None | Unset | UUID):
        freshness (Freshness | None | Unset):
        quality_status (list[str] | None | Unset):
        tag (list[str] | None | Unset):
        q (None | str | Unset):
        include_archived (bool | Unset):  Default: False.
        sort (SortField | Unset): Columns the workspace view can sort by.
        direction (SortDirection | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        include_total (bool | Unset):  Default: True.
        include_facets (bool | Unset):  Default: True.
        include_tag_facets (bool | Unset):  Default: True.
        include_asset_details (bool | Unset):  Default: True.
        include_avatars (bool | Unset):  Default: False.
        include_thumbnails (bool | Unset):  Default: True.
        include_live (bool | Unset):  Default: True.
        live_only (bool | Unset):  Default: False.
        tag_facet_limit (int | Unset):  Default: 100.
        entity_type (list[str] | None | Unset):
        prop (list[str] | None | Unset):
        show_all_strata (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | WorkspaceResponse]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        kind=kind,
        owner_id=owner_id,
        freshness=freshness,
        quality_status=quality_status,
        tag=tag,
        q=q,
        include_archived=include_archived,
        sort=sort,
        direction=direction,
        limit=limit,
        offset=offset,
        include_total=include_total,
        include_facets=include_facets,
        include_tag_facets=include_tag_facets,
        include_asset_details=include_asset_details,
        include_avatars=include_avatars,
        include_thumbnails=include_thumbnails,
        include_live=include_live,
        live_only=live_only,
        tag_facet_limit=tag_facet_limit,
        entity_type=entity_type,
        prop=prop,
        show_all_strata=show_all_strata,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    kind: list[AssetKind] | None | Unset = UNSET,
    owner_id: None | Unset | UUID = UNSET,
    freshness: Freshness | None | Unset = UNSET,
    quality_status: list[str] | None | Unset = UNSET,
    tag: list[str] | None | Unset = UNSET,
    q: None | str | Unset = UNSET,
    include_archived: bool | Unset = False,
    sort: SortField | Unset = UNSET,
    direction: SortDirection | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    include_total: bool | Unset = True,
    include_facets: bool | Unset = True,
    include_tag_facets: bool | Unset = True,
    include_asset_details: bool | Unset = True,
    include_avatars: bool | Unset = False,
    include_thumbnails: bool | Unset = True,
    include_live: bool | Unset = True,
    live_only: bool | Unset = False,
    tag_facet_limit: int | Unset = 100,
    entity_type: list[str] | None | Unset = UNSET,
    prop: list[str] | None | Unset = UNSET,
    show_all_strata: bool | Unset = False,
) -> HTTPValidationError | WorkspaceResponse | None:
    """Get Project Workspace

    Args:
        project_id (UUID):
        kind (list[AssetKind] | None | Unset):
        owner_id (None | Unset | UUID):
        freshness (Freshness | None | Unset):
        quality_status (list[str] | None | Unset):
        tag (list[str] | None | Unset):
        q (None | str | Unset):
        include_archived (bool | Unset):  Default: False.
        sort (SortField | Unset): Columns the workspace view can sort by.
        direction (SortDirection | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        include_total (bool | Unset):  Default: True.
        include_facets (bool | Unset):  Default: True.
        include_tag_facets (bool | Unset):  Default: True.
        include_asset_details (bool | Unset):  Default: True.
        include_avatars (bool | Unset):  Default: False.
        include_thumbnails (bool | Unset):  Default: True.
        include_live (bool | Unset):  Default: True.
        live_only (bool | Unset):  Default: False.
        tag_facet_limit (int | Unset):  Default: 100.
        entity_type (list[str] | None | Unset):
        prop (list[str] | None | Unset):
        show_all_strata (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | WorkspaceResponse
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        kind=kind,
        owner_id=owner_id,
        freshness=freshness,
        quality_status=quality_status,
        tag=tag,
        q=q,
        include_archived=include_archived,
        sort=sort,
        direction=direction,
        limit=limit,
        offset=offset,
        include_total=include_total,
        include_facets=include_facets,
        include_tag_facets=include_tag_facets,
        include_asset_details=include_asset_details,
        include_avatars=include_avatars,
        include_thumbnails=include_thumbnails,
        include_live=include_live,
        live_only=live_only,
        tag_facet_limit=tag_facet_limit,
        entity_type=entity_type,
        prop=prop,
        show_all_strata=show_all_strata,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    kind: list[AssetKind] | None | Unset = UNSET,
    owner_id: None | Unset | UUID = UNSET,
    freshness: Freshness | None | Unset = UNSET,
    quality_status: list[str] | None | Unset = UNSET,
    tag: list[str] | None | Unset = UNSET,
    q: None | str | Unset = UNSET,
    include_archived: bool | Unset = False,
    sort: SortField | Unset = UNSET,
    direction: SortDirection | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    include_total: bool | Unset = True,
    include_facets: bool | Unset = True,
    include_tag_facets: bool | Unset = True,
    include_asset_details: bool | Unset = True,
    include_avatars: bool | Unset = False,
    include_thumbnails: bool | Unset = True,
    include_live: bool | Unset = True,
    live_only: bool | Unset = False,
    tag_facet_limit: int | Unset = 100,
    entity_type: list[str] | None | Unset = UNSET,
    prop: list[str] | None | Unset = UNSET,
    show_all_strata: bool | Unset = False,
) -> Response[HTTPValidationError | WorkspaceResponse]:
    """Get Project Workspace

    Args:
        project_id (UUID):
        kind (list[AssetKind] | None | Unset):
        owner_id (None | Unset | UUID):
        freshness (Freshness | None | Unset):
        quality_status (list[str] | None | Unset):
        tag (list[str] | None | Unset):
        q (None | str | Unset):
        include_archived (bool | Unset):  Default: False.
        sort (SortField | Unset): Columns the workspace view can sort by.
        direction (SortDirection | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        include_total (bool | Unset):  Default: True.
        include_facets (bool | Unset):  Default: True.
        include_tag_facets (bool | Unset):  Default: True.
        include_asset_details (bool | Unset):  Default: True.
        include_avatars (bool | Unset):  Default: False.
        include_thumbnails (bool | Unset):  Default: True.
        include_live (bool | Unset):  Default: True.
        live_only (bool | Unset):  Default: False.
        tag_facet_limit (int | Unset):  Default: 100.
        entity_type (list[str] | None | Unset):
        prop (list[str] | None | Unset):
        show_all_strata (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | WorkspaceResponse]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        kind=kind,
        owner_id=owner_id,
        freshness=freshness,
        quality_status=quality_status,
        tag=tag,
        q=q,
        include_archived=include_archived,
        sort=sort,
        direction=direction,
        limit=limit,
        offset=offset,
        include_total=include_total,
        include_facets=include_facets,
        include_tag_facets=include_tag_facets,
        include_asset_details=include_asset_details,
        include_avatars=include_avatars,
        include_thumbnails=include_thumbnails,
        include_live=include_live,
        live_only=live_only,
        tag_facet_limit=tag_facet_limit,
        entity_type=entity_type,
        prop=prop,
        show_all_strata=show_all_strata,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    kind: list[AssetKind] | None | Unset = UNSET,
    owner_id: None | Unset | UUID = UNSET,
    freshness: Freshness | None | Unset = UNSET,
    quality_status: list[str] | None | Unset = UNSET,
    tag: list[str] | None | Unset = UNSET,
    q: None | str | Unset = UNSET,
    include_archived: bool | Unset = False,
    sort: SortField | Unset = UNSET,
    direction: SortDirection | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    include_total: bool | Unset = True,
    include_facets: bool | Unset = True,
    include_tag_facets: bool | Unset = True,
    include_asset_details: bool | Unset = True,
    include_avatars: bool | Unset = False,
    include_thumbnails: bool | Unset = True,
    include_live: bool | Unset = True,
    live_only: bool | Unset = False,
    tag_facet_limit: int | Unset = 100,
    entity_type: list[str] | None | Unset = UNSET,
    prop: list[str] | None | Unset = UNSET,
    show_all_strata: bool | Unset = False,
) -> HTTPValidationError | WorkspaceResponse | None:
    """Get Project Workspace

    Args:
        project_id (UUID):
        kind (list[AssetKind] | None | Unset):
        owner_id (None | Unset | UUID):
        freshness (Freshness | None | Unset):
        quality_status (list[str] | None | Unset):
        tag (list[str] | None | Unset):
        q (None | str | Unset):
        include_archived (bool | Unset):  Default: False.
        sort (SortField | Unset): Columns the workspace view can sort by.
        direction (SortDirection | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        include_total (bool | Unset):  Default: True.
        include_facets (bool | Unset):  Default: True.
        include_tag_facets (bool | Unset):  Default: True.
        include_asset_details (bool | Unset):  Default: True.
        include_avatars (bool | Unset):  Default: False.
        include_thumbnails (bool | Unset):  Default: True.
        include_live (bool | Unset):  Default: True.
        live_only (bool | Unset):  Default: False.
        tag_facet_limit (int | Unset):  Default: 100.
        entity_type (list[str] | None | Unset):
        prop (list[str] | None | Unset):
        show_all_strata (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | WorkspaceResponse
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            kind=kind,
            owner_id=owner_id,
            freshness=freshness,
            quality_status=quality_status,
            tag=tag,
            q=q,
            include_archived=include_archived,
            sort=sort,
            direction=direction,
            limit=limit,
            offset=offset,
            include_total=include_total,
            include_facets=include_facets,
            include_tag_facets=include_tag_facets,
            include_asset_details=include_asset_details,
            include_avatars=include_avatars,
            include_thumbnails=include_thumbnails,
            include_live=include_live,
            live_only=live_only,
            tag_facet_limit=tag_facet_limit,
            entity_type=entity_type,
            prop=prop,
            show_all_strata=show_all_strata,
        )
    ).parsed
