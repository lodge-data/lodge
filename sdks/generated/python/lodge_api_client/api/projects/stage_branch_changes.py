from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.project_branch_change_stage import ProjectBranchChangeStage
from ...models.project_branch_stage_read import ProjectBranchStageRead
from ...types import Response


def _get_kwargs(
    branch_id: UUID,
    *,
    body: ProjectBranchChangeStage,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/pipelines/branches/{branch_id}/changes/stage".format(
            branch_id=quote(str(branch_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | ProjectBranchStageRead | None:
    if response.status_code == 200:
        response_200 = ProjectBranchStageRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | ProjectBranchStageRead]:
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
    body: ProjectBranchChangeStage,
) -> Response[HTTPValidationError | ProjectBranchStageRead]:
    """Stage Branch Changes

     Stage (or unstage) up to 1,000 listed changes, or every change matching filters.

    ``all_matching`` with no filter and no ``limit`` stages or unstages the
    whole branch with one branch write. ``limit`` flips at most that many
    matching changes in review order, so a large branch can be committed in
    parts. 404 when a listed change is not on this branch; 409 when the branch
    is not writable (a branch job is running).

    Args:
        branch_id (UUID):
        body (ProjectBranchChangeStage): Stage or unstage listed changes, or every change matching
            the review filters.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchStageRead]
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
    body: ProjectBranchChangeStage,
) -> HTTPValidationError | ProjectBranchStageRead | None:
    """Stage Branch Changes

     Stage (or unstage) up to 1,000 listed changes, or every change matching filters.

    ``all_matching`` with no filter and no ``limit`` stages or unstages the
    whole branch with one branch write. ``limit`` flips at most that many
    matching changes in review order, so a large branch can be committed in
    parts. 404 when a listed change is not on this branch; 409 when the branch
    is not writable (a branch job is running).

    Args:
        branch_id (UUID):
        body (ProjectBranchChangeStage): Stage or unstage listed changes, or every change matching
            the review filters.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchStageRead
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
    body: ProjectBranchChangeStage,
) -> Response[HTTPValidationError | ProjectBranchStageRead]:
    """Stage Branch Changes

     Stage (or unstage) up to 1,000 listed changes, or every change matching filters.

    ``all_matching`` with no filter and no ``limit`` stages or unstages the
    whole branch with one branch write. ``limit`` flips at most that many
    matching changes in review order, so a large branch can be committed in
    parts. 404 when a listed change is not on this branch; 409 when the branch
    is not writable (a branch job is running).

    Args:
        branch_id (UUID):
        body (ProjectBranchChangeStage): Stage or unstage listed changes, or every change matching
            the review filters.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchStageRead]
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
    body: ProjectBranchChangeStage,
) -> HTTPValidationError | ProjectBranchStageRead | None:
    """Stage Branch Changes

     Stage (or unstage) up to 1,000 listed changes, or every change matching filters.

    ``all_matching`` with no filter and no ``limit`` stages or unstages the
    whole branch with one branch write. ``limit`` flips at most that many
    matching changes in review order, so a large branch can be committed in
    parts. 404 when a listed change is not on this branch; 409 when the branch
    is not writable (a branch job is running).

    Args:
        branch_id (UUID):
        body (ProjectBranchChangeStage): Stage or unstage listed changes, or every change matching
            the review filters.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchStageRead
    """

    return (
        await asyncio_detailed(
            branch_id=branch_id,
            client=client,
            body=body,
        )
    ).parsed
