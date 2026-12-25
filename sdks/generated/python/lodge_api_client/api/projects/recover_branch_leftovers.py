from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.project_branch_merge_run_read import ProjectBranchMergeRunRead
from ...types import Response


def _get_kwargs(
    branch_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/pipelines/branches/{branch_id}/recover-leftovers".format(
            branch_id=quote(str(branch_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | ProjectBranchMergeRunRead | None:
    if response.status_code == 202:
        response_202 = ProjectBranchMergeRunRead.from_dict(response.json())

        return response_202

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[HTTPValidationError | ProjectBranchMergeRunRead]:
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
) -> Response[HTTPValidationError | ProjectBranchMergeRunRead]:
    """Recover Project Branch Leftovers

     Reopen the uncommitted changes a merge left out of Main as an active branch.

    The changes keep their ids, ledger and history; the new branch is reviewed,
    committed and merged like any other. A change whose rows no longer exist is
    set aside and counted, not reopened. 202 with the background
    ``recover_leftovers`` run; poll ``GET /branch-runs/{run_id}``, whose report
    names the recovered branch. A retry while the run is active returns it, and
    a retry after it succeeded returns the finished run with 200. 409 when the
    branch never merged, its merge left nothing uncommitted, or another branch
    job is running.

    Args:
        branch_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchMergeRunRead]
    """

    kwargs = _get_kwargs(
        branch_id=branch_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | ProjectBranchMergeRunRead | None:
    """Recover Project Branch Leftovers

     Reopen the uncommitted changes a merge left out of Main as an active branch.

    The changes keep their ids, ledger and history; the new branch is reviewed,
    committed and merged like any other. A change whose rows no longer exist is
    set aside and counted, not reopened. 202 with the background
    ``recover_leftovers`` run; poll ``GET /branch-runs/{run_id}``, whose report
    names the recovered branch. A retry while the run is active returns it, and
    a retry after it succeeded returns the finished run with 200. 409 when the
    branch never merged, its merge left nothing uncommitted, or another branch
    job is running.

    Args:
        branch_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchMergeRunRead
    """

    return sync_detailed(
        branch_id=branch_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | ProjectBranchMergeRunRead]:
    """Recover Project Branch Leftovers

     Reopen the uncommitted changes a merge left out of Main as an active branch.

    The changes keep their ids, ledger and history; the new branch is reviewed,
    committed and merged like any other. A change whose rows no longer exist is
    set aside and counted, not reopened. 202 with the background
    ``recover_leftovers`` run; poll ``GET /branch-runs/{run_id}``, whose report
    names the recovered branch. A retry while the run is active returns it, and
    a retry after it succeeded returns the finished run with 200. 409 when the
    branch never merged, its merge left nothing uncommitted, or another branch
    job is running.

    Args:
        branch_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchMergeRunRead]
    """

    kwargs = _get_kwargs(
        branch_id=branch_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | ProjectBranchMergeRunRead | None:
    """Recover Project Branch Leftovers

     Reopen the uncommitted changes a merge left out of Main as an active branch.

    The changes keep their ids, ledger and history; the new branch is reviewed,
    committed and merged like any other. A change whose rows no longer exist is
    set aside and counted, not reopened. 202 with the background
    ``recover_leftovers`` run; poll ``GET /branch-runs/{run_id}``, whose report
    names the recovered branch. A retry while the run is active returns it, and
    a retry after it succeeded returns the finished run with 200. 409 when the
    branch never merged, its merge left nothing uncommitted, or another branch
    job is running.

    Args:
        branch_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchMergeRunRead
    """

    return (
        await asyncio_detailed(
            branch_id=branch_id,
            client=client,
        )
    ).parsed
