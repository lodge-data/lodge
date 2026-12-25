from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.project_branch_merge_create import ProjectBranchMergeCreate
from ...models.project_branch_merge_run_read import ProjectBranchMergeRunRead
from ...types import Response


def _get_kwargs(
    branch_id: UUID,
    *,
    body: ProjectBranchMergeCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/pipelines/branches/{branch_id}/merge".format(
            branch_id=quote(str(branch_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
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
    body: ProjectBranchMergeCreate,
) -> Response[HTTPValidationError | ProjectBranchMergeRunRead]:
    """Merge Project Branch

     Start (or rejoin) the branch's Check & merge run.

    An API key needs ``merge:branches``, which is off by default; without it
    the answer is 403 and an operator runs Check & merge in Lodge. The run
    checks readiness first and fails, merging nothing, on a conflict or a
    failed check. 202 with a queued or running run; poll
    ``GET /branch-runs/{run_id}``. A retry while that run is active returns the
    same run, and a retry after it succeeded returns the finished run with 200,
    so a caller that lost the response never starts a second merge. 409 when no
    merge was started: no commit, another branch job running, or a latest
    commit other than ``expected_commit_id``.

    Args:
        branch_id (UUID):
        body (ProjectBranchMergeCreate): Merge the branch's latest commit into Main, as Check &
            merge does.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchMergeRunRead]
    """

    kwargs = _get_kwargs(
        branch_id=branch_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ProjectBranchMergeCreate,
) -> HTTPValidationError | ProjectBranchMergeRunRead | None:
    """Merge Project Branch

     Start (or rejoin) the branch's Check & merge run.

    An API key needs ``merge:branches``, which is off by default; without it
    the answer is 403 and an operator runs Check & merge in Lodge. The run
    checks readiness first and fails, merging nothing, on a conflict or a
    failed check. 202 with a queued or running run; poll
    ``GET /branch-runs/{run_id}``. A retry while that run is active returns the
    same run, and a retry after it succeeded returns the finished run with 200,
    so a caller that lost the response never starts a second merge. 409 when no
    merge was started: no commit, another branch job running, or a latest
    commit other than ``expected_commit_id``.

    Args:
        branch_id (UUID):
        body (ProjectBranchMergeCreate): Merge the branch's latest commit into Main, as Check &
            merge does.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchMergeRunRead
    """

    return sync_detailed(
        branch_id=branch_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ProjectBranchMergeCreate,
) -> Response[HTTPValidationError | ProjectBranchMergeRunRead]:
    """Merge Project Branch

     Start (or rejoin) the branch's Check & merge run.

    An API key needs ``merge:branches``, which is off by default; without it
    the answer is 403 and an operator runs Check & merge in Lodge. The run
    checks readiness first and fails, merging nothing, on a conflict or a
    failed check. 202 with a queued or running run; poll
    ``GET /branch-runs/{run_id}``. A retry while that run is active returns the
    same run, and a retry after it succeeded returns the finished run with 200,
    so a caller that lost the response never starts a second merge. 409 when no
    merge was started: no commit, another branch job running, or a latest
    commit other than ``expected_commit_id``.

    Args:
        branch_id (UUID):
        body (ProjectBranchMergeCreate): Merge the branch's latest commit into Main, as Check &
            merge does.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchMergeRunRead]
    """

    kwargs = _get_kwargs(
        branch_id=branch_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ProjectBranchMergeCreate,
) -> HTTPValidationError | ProjectBranchMergeRunRead | None:
    """Merge Project Branch

     Start (or rejoin) the branch's Check & merge run.

    An API key needs ``merge:branches``, which is off by default; without it
    the answer is 403 and an operator runs Check & merge in Lodge. The run
    checks readiness first and fails, merging nothing, on a conflict or a
    failed check. 202 with a queued or running run; poll
    ``GET /branch-runs/{run_id}``. A retry while that run is active returns the
    same run, and a retry after it succeeded returns the finished run with 200,
    so a caller that lost the response never starts a second merge. 409 when no
    merge was started: no commit, another branch job running, or a latest
    commit other than ``expected_commit_id``.

    Args:
        branch_id (UUID):
        body (ProjectBranchMergeCreate): Merge the branch's latest commit into Main, as Check &
            merge does.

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
            body=body,
        )
    ).parsed
