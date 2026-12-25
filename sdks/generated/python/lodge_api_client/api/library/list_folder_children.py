from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.asset_kind import AssetKind
from ...models.children_page import ChildrenPage
from ...models.http_validation_error import HTTPValidationError
from ...models.list_folder_children_direction import ListFolderChildrenDirection
from ...models.list_folder_children_sort import ListFolderChildrenSort
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    folder_id: str,
    *,
    sort: ListFolderChildrenSort | Unset = ListFolderChildrenSort.NAME,
    direction: ListFolderChildrenDirection | Unset = ListFolderChildrenDirection.ASC,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    kind: list[AssetKind] | None | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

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

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/library/folders/{folder_id}/children".format(
            project_id=quote(str(project_id), safe=""),
            folder_id=quote(str(folder_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> ChildrenPage | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = ChildrenPage.from_dict(response.json())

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
) -> Response[ChildrenPage | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    folder_id: str,
    *,
    client: AuthenticatedClient,
    sort: ListFolderChildrenSort | Unset = ListFolderChildrenSort.NAME,
    direction: ListFolderChildrenDirection | Unset = ListFolderChildrenDirection.ASC,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    kind: list[AssetKind] | None | Unset = UNSET,
) -> Response[ChildrenPage | HTTPValidationError]:
    """List Folder Children

    Args:
        project_id (UUID):
        folder_id (str):
        sort (ListFolderChildrenSort | Unset):  Default: ListFolderChildrenSort.NAME.
        direction (ListFolderChildrenDirection | Unset):  Default:
            ListFolderChildrenDirection.ASC.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        kind (list[AssetKind] | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ChildrenPage | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        folder_id=folder_id,
        sort=sort,
        direction=direction,
        limit=limit,
        offset=offset,
        kind=kind,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    folder_id: str,
    *,
    client: AuthenticatedClient,
    sort: ListFolderChildrenSort | Unset = ListFolderChildrenSort.NAME,
    direction: ListFolderChildrenDirection | Unset = ListFolderChildrenDirection.ASC,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    kind: list[AssetKind] | None | Unset = UNSET,
) -> ChildrenPage | HTTPValidationError | None:
    """List Folder Children

    Args:
        project_id (UUID):
        folder_id (str):
        sort (ListFolderChildrenSort | Unset):  Default: ListFolderChildrenSort.NAME.
        direction (ListFolderChildrenDirection | Unset):  Default:
            ListFolderChildrenDirection.ASC.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        kind (list[AssetKind] | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ChildrenPage | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        folder_id=folder_id,
        client=client,
        sort=sort,
        direction=direction,
        limit=limit,
        offset=offset,
        kind=kind,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    folder_id: str,
    *,
    client: AuthenticatedClient,
    sort: ListFolderChildrenSort | Unset = ListFolderChildrenSort.NAME,
    direction: ListFolderChildrenDirection | Unset = ListFolderChildrenDirection.ASC,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    kind: list[AssetKind] | None | Unset = UNSET,
) -> Response[ChildrenPage | HTTPValidationError]:
    """List Folder Children

    Args:
        project_id (UUID):
        folder_id (str):
        sort (ListFolderChildrenSort | Unset):  Default: ListFolderChildrenSort.NAME.
        direction (ListFolderChildrenDirection | Unset):  Default:
            ListFolderChildrenDirection.ASC.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        kind (list[AssetKind] | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ChildrenPage | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        folder_id=folder_id,
        sort=sort,
        direction=direction,
        limit=limit,
        offset=offset,
        kind=kind,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    folder_id: str,
    *,
    client: AuthenticatedClient,
    sort: ListFolderChildrenSort | Unset = ListFolderChildrenSort.NAME,
    direction: ListFolderChildrenDirection | Unset = ListFolderChildrenDirection.ASC,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    kind: list[AssetKind] | None | Unset = UNSET,
) -> ChildrenPage | HTTPValidationError | None:
    """List Folder Children

    Args:
        project_id (UUID):
        folder_id (str):
        sort (ListFolderChildrenSort | Unset):  Default: ListFolderChildrenSort.NAME.
        direction (ListFolderChildrenDirection | Unset):  Default:
            ListFolderChildrenDirection.ASC.
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        kind (list[AssetKind] | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ChildrenPage | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            folder_id=folder_id,
            client=client,
            sort=sort,
            direction=direction,
            limit=limit,
            offset=offset,
            kind=kind,
        )
    ).parsed
