from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.project_branch_commit_create import ProjectBranchCommitCreate
from ...models.project_branch_commit_read import ProjectBranchCommitRead
from ...models.project_branch_merge_run_read import ProjectBranchMergeRunRead
from ...types import Response


def _get_kwargs(
    branch_id: UUID,
    *,
    body: ProjectBranchCommitCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/pipelines/branches/{branch_id}/commits".format(
            branch_id=quote(str(branch_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | ProjectBranchCommitRead | ProjectBranchMergeRunRead | None:
    if response.status_code == 201:

        def _parse_response_201(data: object) -> ProjectBranchCommitRead | ProjectBranchMergeRunRead:
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                response_201_type_0 = ProjectBranchCommitRead.from_dict(data)

                return response_201_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            if not isinstance(data, dict):
                raise TypeError()
            response_201_type_1 = ProjectBranchMergeRunRead.from_dict(data)

            return response_201_type_1

        response_201 = _parse_response_201(response.json())

        return response_201

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[HTTPValidationError | ProjectBranchCommitRead | ProjectBranchMergeRunRead]:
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
    body: ProjectBranchCommitCreate,
) -> Response[HTTPValidationError | ProjectBranchCommitRead | ProjectBranchMergeRunRead]:
    """Commit Project Branch

     Commit every staged change, like ``git commit``.

    201 with the commit when it fits in this request, and ``uncommitted_after``,
    the changes it did not include. A larger staging is never refused or
    split: 202 with the background ``commit`` run that takes all of it; poll
    ``GET /branch-runs/{run_id}``.

    Args:
        branch_id (UUID):
        body (ProjectBranchCommitCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchCommitRead | ProjectBranchMergeRunRead]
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
    body: ProjectBranchCommitCreate,
) -> HTTPValidationError | ProjectBranchCommitRead | ProjectBranchMergeRunRead | None:
    """Commit Project Branch

     Commit every staged change, like ``git commit``.

    201 with the commit when it fits in this request, and ``uncommitted_after``,
    the changes it did not include. A larger staging is never refused or
    split: 202 with the background ``commit`` run that takes all of it; poll
    ``GET /branch-runs/{run_id}``.

    Args:
        branch_id (UUID):
        body (ProjectBranchCommitCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchCommitRead | ProjectBranchMergeRunRead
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
    body: ProjectBranchCommitCreate,
) -> Response[HTTPValidationError | ProjectBranchCommitRead | ProjectBranchMergeRunRead]:
    """Commit Project Branch

     Commit every staged change, like ``git commit``.

    201 with the commit when it fits in this request, and ``uncommitted_after``,
    the changes it did not include. A larger staging is never refused or
    split: 202 with the background ``commit`` run that takes all of it; poll
    ``GET /branch-runs/{run_id}``.

    Args:
        branch_id (UUID):
        body (ProjectBranchCommitCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchCommitRead | ProjectBranchMergeRunRead]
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
    body: ProjectBranchCommitCreate,
) -> HTTPValidationError | ProjectBranchCommitRead | ProjectBranchMergeRunRead | None:
    """Commit Project Branch

     Commit every staged change, like ``git commit``.

    201 with the commit when it fits in this request, and ``uncommitted_after``,
    the changes it did not include. A larger staging is never refused or
    split: 202 with the background ``commit`` run that takes all of it; poll
    ``GET /branch-runs/{run_id}``.

    Args:
        branch_id (UUID):
        body (ProjectBranchCommitCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchCommitRead | ProjectBranchMergeRunRead
    """

    return (
        await asyncio_detailed(
            branch_id=branch_id,
            client=client,
            body=body,
        )
    ).parsed
