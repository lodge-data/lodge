from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_row import EntityRow
from ...models.http_validation_error import HTTPValidationError
from ...models.list_entities_view import ListEntitiesView
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    project_id: UUID,
    entity_type: None | str | Unset = UNSET,
    source_document_id: None | Unset | UUID = UNSET,
    prop: list[str] | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    include_all: bool | Unset = False,
    view: ListEntitiesView | Unset = ListEntitiesView.FULL,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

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

    params["limit"] = limit

    params["offset"] = offset

    params["include_all"] = include_all

    json_view: str | Unset = UNSET
    if not isinstance(view, Unset):
        json_view = view.value

    params["view"] = json_view

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/entities",
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[EntityRow] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = EntityRow.from_dict(response_200_item_data)

            response_200.append(response_200_item)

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
) -> Response[HTTPValidationError | list[EntityRow]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    entity_type: None | str | Unset = UNSET,
    source_document_id: None | Unset | UUID = UNSET,
    prop: list[str] | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    include_all: bool | Unset = False,
    view: ListEntitiesView | Unset = ListEntitiesView.FULL,
) -> Response[HTTPValidationError | list[EntityRow]]:
    """List Entities

     List a bounded page of world entities with stored avatar URLs.

    Only records the caller can read are listed. The summary view omits profiles,
    merged aggregates, properties, aliases, sources, and context. Directory
    and picker surfaces should use it to avoid fetching detail they do not
    render; the full view remains the compatibility default. Apps that need
    ordering, projection, keyset paging or totals use ``/entities/page``.

    Args:
        project_id (UUID):
        entity_type (None | str | Unset):
        source_document_id (None | Unset | UUID):
        prop (list[str] | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        include_all (bool | Unset):  Default: False.
        view (ListEntitiesView | Unset):  Default: ListEntitiesView.FULL.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[EntityRow]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        entity_type=entity_type,
        source_document_id=source_document_id,
        prop=prop,
        limit=limit,
        offset=offset,
        include_all=include_all,
        view=view,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    entity_type: None | str | Unset = UNSET,
    source_document_id: None | Unset | UUID = UNSET,
    prop: list[str] | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    include_all: bool | Unset = False,
    view: ListEntitiesView | Unset = ListEntitiesView.FULL,
) -> HTTPValidationError | list[EntityRow] | None:
    """List Entities

     List a bounded page of world entities with stored avatar URLs.

    Only records the caller can read are listed. The summary view omits profiles,
    merged aggregates, properties, aliases, sources, and context. Directory
    and picker surfaces should use it to avoid fetching detail they do not
    render; the full view remains the compatibility default. Apps that need
    ordering, projection, keyset paging or totals use ``/entities/page``.

    Args:
        project_id (UUID):
        entity_type (None | str | Unset):
        source_document_id (None | Unset | UUID):
        prop (list[str] | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        include_all (bool | Unset):  Default: False.
        view (ListEntitiesView | Unset):  Default: ListEntitiesView.FULL.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[EntityRow]
    """

    return sync_detailed(
        client=client,
        project_id=project_id,
        entity_type=entity_type,
        source_document_id=source_document_id,
        prop=prop,
        limit=limit,
        offset=offset,
        include_all=include_all,
        view=view,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    entity_type: None | str | Unset = UNSET,
    source_document_id: None | Unset | UUID = UNSET,
    prop: list[str] | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    include_all: bool | Unset = False,
    view: ListEntitiesView | Unset = ListEntitiesView.FULL,
) -> Response[HTTPValidationError | list[EntityRow]]:
    """List Entities

     List a bounded page of world entities with stored avatar URLs.

    Only records the caller can read are listed. The summary view omits profiles,
    merged aggregates, properties, aliases, sources, and context. Directory
    and picker surfaces should use it to avoid fetching detail they do not
    render; the full view remains the compatibility default. Apps that need
    ordering, projection, keyset paging or totals use ``/entities/page``.

    Args:
        project_id (UUID):
        entity_type (None | str | Unset):
        source_document_id (None | Unset | UUID):
        prop (list[str] | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        include_all (bool | Unset):  Default: False.
        view (ListEntitiesView | Unset):  Default: ListEntitiesView.FULL.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[EntityRow]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        entity_type=entity_type,
        source_document_id=source_document_id,
        prop=prop,
        limit=limit,
        offset=offset,
        include_all=include_all,
        view=view,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    entity_type: None | str | Unset = UNSET,
    source_document_id: None | Unset | UUID = UNSET,
    prop: list[str] | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    include_all: bool | Unset = False,
    view: ListEntitiesView | Unset = ListEntitiesView.FULL,
) -> HTTPValidationError | list[EntityRow] | None:
    """List Entities

     List a bounded page of world entities with stored avatar URLs.

    Only records the caller can read are listed. The summary view omits profiles,
    merged aggregates, properties, aliases, sources, and context. Directory
    and picker surfaces should use it to avoid fetching detail they do not
    render; the full view remains the compatibility default. Apps that need
    ordering, projection, keyset paging or totals use ``/entities/page``.

    Args:
        project_id (UUID):
        entity_type (None | str | Unset):
        source_document_id (None | Unset | UUID):
        prop (list[str] | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        include_all (bool | Unset):  Default: False.
        view (ListEntitiesView | Unset):  Default: ListEntitiesView.FULL.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[EntityRow]
    """

    return (
        await asyncio_detailed(
            client=client,
            project_id=project_id,
            entity_type=entity_type,
            source_document_id=source_document_id,
            prop=prop,
            limit=limit,
            offset=offset,
            include_all=include_all,
            view=view,
        )
    ).parsed
