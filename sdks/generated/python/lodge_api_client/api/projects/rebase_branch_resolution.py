from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.branch_resolution_rebase_run_read import BranchResolutionRebaseRunRead
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    branch_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/pipelines/branches/{branch_id}/resolution-rebase".format(
            branch_id=quote(str(branch_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> BranchResolutionRebaseRunRead | HTTPValidationError | None:
    if response.status_code == 202:
        response_202 = BranchResolutionRebaseRunRead.from_dict(response.json())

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
) -> Response[BranchResolutionRebaseRunRead | HTTPValidationError]:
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
) -> Response[BranchResolutionRebaseRunRead | HTTPValidationError]:
    """Rebase Project Branch Resolution

     Rebase the branch's identity resolution onto Main's current revision.

    Check & merge fails ``identity_resolution`` when the branch's resolution no
    longer builds on Main's: Main resolved again after the branch did, or a
    repair on the branch rebuilt its graph. The rebase starts a new branch
    revision from Main's active revision and replays the merges only the
    branch holds, honoring cannot-links, so Main keeps every merge it has and
    the branch keeps its own; the branch then merges as a fast-forward. 202
    with a queued resolution run; poll
    ``GET /api/admin/entity-resolution-runs/{run_id}``. A retry while it is
    active returns the same run. 409 when the branch has not resolved, Main
    has no resolution, or the branch already builds on Main's.

    Args:
        branch_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[BranchResolutionRebaseRunRead | HTTPValidationError]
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
) -> BranchResolutionRebaseRunRead | HTTPValidationError | None:
    """Rebase Project Branch Resolution

     Rebase the branch's identity resolution onto Main's current revision.

    Check & merge fails ``identity_resolution`` when the branch's resolution no
    longer builds on Main's: Main resolved again after the branch did, or a
    repair on the branch rebuilt its graph. The rebase starts a new branch
    revision from Main's active revision and replays the merges only the
    branch holds, honoring cannot-links, so Main keeps every merge it has and
    the branch keeps its own; the branch then merges as a fast-forward. 202
    with a queued resolution run; poll
    ``GET /api/admin/entity-resolution-runs/{run_id}``. A retry while it is
    active returns the same run. 409 when the branch has not resolved, Main
    has no resolution, or the branch already builds on Main's.

    Args:
        branch_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        BranchResolutionRebaseRunRead | HTTPValidationError
    """

    return sync_detailed(
        branch_id=branch_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[BranchResolutionRebaseRunRead | HTTPValidationError]:
    """Rebase Project Branch Resolution

     Rebase the branch's identity resolution onto Main's current revision.

    Check & merge fails ``identity_resolution`` when the branch's resolution no
    longer builds on Main's: Main resolved again after the branch did, or a
    repair on the branch rebuilt its graph. The rebase starts a new branch
    revision from Main's active revision and replays the merges only the
    branch holds, honoring cannot-links, so Main keeps every merge it has and
    the branch keeps its own; the branch then merges as a fast-forward. 202
    with a queued resolution run; poll
    ``GET /api/admin/entity-resolution-runs/{run_id}``. A retry while it is
    active returns the same run. 409 when the branch has not resolved, Main
    has no resolution, or the branch already builds on Main's.

    Args:
        branch_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[BranchResolutionRebaseRunRead | HTTPValidationError]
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
) -> BranchResolutionRebaseRunRead | HTTPValidationError | None:
    """Rebase Project Branch Resolution

     Rebase the branch's identity resolution onto Main's current revision.

    Check & merge fails ``identity_resolution`` when the branch's resolution no
    longer builds on Main's: Main resolved again after the branch did, or a
    repair on the branch rebuilt its graph. The rebase starts a new branch
    revision from Main's active revision and replays the merges only the
    branch holds, honoring cannot-links, so Main keeps every merge it has and
    the branch keeps its own; the branch then merges as a fast-forward. 202
    with a queued resolution run; poll
    ``GET /api/admin/entity-resolution-runs/{run_id}``. A retry while it is
    active returns the same run. 409 when the branch has not resolved, Main
    has no resolution, or the branch already builds on Main's.

    Args:
        branch_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        BranchResolutionRebaseRunRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            branch_id=branch_id,
            client=client,
        )
    ).parsed
