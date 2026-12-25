from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.list_branch_changes_state_type_0 import ListBranchChangesStateType0
from ...models.project_branch_review_read import ProjectBranchReviewRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    branch_id: UUID,
    *,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    search: None | str | Unset = UNSET,
    state: ListBranchChangesStateType0 | None | Unset = UNSET,
    kind: None | str | Unset = UNSET,
    commit_id: None | Unset | UUID = UNSET,
    merged: bool | Unset = False,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["limit"] = limit

    params["offset"] = offset

    json_search: None | str | Unset
    if isinstance(search, Unset):
        json_search = UNSET
    else:
        json_search = search
    params["search"] = json_search

    json_state: None | str | Unset
    if isinstance(state, Unset):
        json_state = UNSET
    elif isinstance(state, ListBranchChangesStateType0):
        json_state = state.value
    else:
        json_state = state
    params["state"] = json_state

    json_kind: None | str | Unset
    if isinstance(kind, Unset):
        json_kind = UNSET
    else:
        json_kind = kind
    params["kind"] = json_kind

    json_commit_id: None | str | Unset
    if isinstance(commit_id, Unset):
        json_commit_id = UNSET
    elif isinstance(commit_id, UUID):
        json_commit_id = str(commit_id)
    else:
        json_commit_id = commit_id
    params["commit_id"] = json_commit_id

    params["merged"] = merged

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/admin/pipelines/branches/{branch_id}/changes".format(
            branch_id=quote(str(branch_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | ProjectBranchReviewRead | None:
    if response.status_code == 200:
        response_200 = ProjectBranchReviewRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | ProjectBranchReviewRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    search: None | str | Unset = UNSET,
    state: ListBranchChangesStateType0 | None | Unset = UNSET,
    kind: None | str | Unset = UNSET,
    commit_id: None | Unset | UUID = UNSET,
    merged: bool | Unset = False,
) -> Response[HTTPValidationError | ProjectBranchReviewRead]:
    """Review Branch

    Args:
        branch_id (UUID):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        search (None | str | Unset):
        state (ListBranchChangesStateType0 | None | Unset):
        kind (None | str | Unset):
        commit_id (None | Unset | UUID):
        merged (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchReviewRead]
    """

    kwargs = _get_kwargs(
        branch_id=branch_id,
        limit=limit,
        offset=offset,
        search=search,
        state=state,
        kind=kind,
        commit_id=commit_id,
        merged=merged,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    search: None | str | Unset = UNSET,
    state: ListBranchChangesStateType0 | None | Unset = UNSET,
    kind: None | str | Unset = UNSET,
    commit_id: None | Unset | UUID = UNSET,
    merged: bool | Unset = False,
) -> HTTPValidationError | ProjectBranchReviewRead | None:
    """Review Branch

    Args:
        branch_id (UUID):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        search (None | str | Unset):
        state (ListBranchChangesStateType0 | None | Unset):
        kind (None | str | Unset):
        commit_id (None | Unset | UUID):
        merged (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchReviewRead
    """

    return sync_detailed(
        branch_id=branch_id,
        client=client,
        limit=limit,
        offset=offset,
        search=search,
        state=state,
        kind=kind,
        commit_id=commit_id,
        merged=merged,
    ).parsed


async def asyncio_detailed(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    search: None | str | Unset = UNSET,
    state: ListBranchChangesStateType0 | None | Unset = UNSET,
    kind: None | str | Unset = UNSET,
    commit_id: None | Unset | UUID = UNSET,
    merged: bool | Unset = False,
) -> Response[HTTPValidationError | ProjectBranchReviewRead]:
    """Review Branch

    Args:
        branch_id (UUID):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        search (None | str | Unset):
        state (ListBranchChangesStateType0 | None | Unset):
        kind (None | str | Unset):
        commit_id (None | Unset | UUID):
        merged (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchReviewRead]
    """

    kwargs = _get_kwargs(
        branch_id=branch_id,
        limit=limit,
        offset=offset,
        search=search,
        state=state,
        kind=kind,
        commit_id=commit_id,
        merged=merged,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    search: None | str | Unset = UNSET,
    state: ListBranchChangesStateType0 | None | Unset = UNSET,
    kind: None | str | Unset = UNSET,
    commit_id: None | Unset | UUID = UNSET,
    merged: bool | Unset = False,
) -> HTTPValidationError | ProjectBranchReviewRead | None:
    """Review Branch

    Args:
        branch_id (UUID):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        search (None | str | Unset):
        state (ListBranchChangesStateType0 | None | Unset):
        kind (None | str | Unset):
        commit_id (None | Unset | UUID):
        merged (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchReviewRead
    """

    return (
        await asyncio_detailed(
            branch_id=branch_id,
            client=client,
            limit=limit,
            offset=offset,
            search=search,
            state=state,
            kind=kind,
            commit_id=commit_id,
            merged=merged,
        )
    ).parsed
