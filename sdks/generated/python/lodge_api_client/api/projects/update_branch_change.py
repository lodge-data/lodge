from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.project_branch_change_read import ProjectBranchChangeRead
from ...models.project_branch_change_update import ProjectBranchChangeUpdate
from ...types import Response


def _get_kwargs(
    branch_id: UUID,
    change_id: UUID,
    *,
    body: ProjectBranchChangeUpdate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/admin/pipelines/branches/{branch_id}/changes/{change_id}".format(
            branch_id=quote(str(branch_id), safe=""),
            change_id=quote(str(change_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | ProjectBranchChangeRead | None:
    if response.status_code == 200:
        response_200 = ProjectBranchChangeRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | ProjectBranchChangeRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    branch_id: UUID,
    change_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ProjectBranchChangeUpdate,
) -> Response[HTTPValidationError | ProjectBranchChangeRead]:
    """Update Branch Change

    Args:
        branch_id (UUID):
        change_id (UUID):
        body (ProjectBranchChangeUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchChangeRead]
    """

    kwargs = _get_kwargs(
        branch_id=branch_id,
        change_id=change_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    branch_id: UUID,
    change_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ProjectBranchChangeUpdate,
) -> HTTPValidationError | ProjectBranchChangeRead | None:
    """Update Branch Change

    Args:
        branch_id (UUID):
        change_id (UUID):
        body (ProjectBranchChangeUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchChangeRead
    """

    return sync_detailed(
        branch_id=branch_id,
        change_id=change_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    branch_id: UUID,
    change_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ProjectBranchChangeUpdate,
) -> Response[HTTPValidationError | ProjectBranchChangeRead]:
    """Update Branch Change

    Args:
        branch_id (UUID):
        change_id (UUID):
        body (ProjectBranchChangeUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchChangeRead]
    """

    kwargs = _get_kwargs(
        branch_id=branch_id,
        change_id=change_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    branch_id: UUID,
    change_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ProjectBranchChangeUpdate,
) -> HTTPValidationError | ProjectBranchChangeRead | None:
    """Update Branch Change

    Args:
        branch_id (UUID):
        change_id (UUID):
        body (ProjectBranchChangeUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchChangeRead
    """

    return (
        await asyncio_detailed(
            branch_id=branch_id,
            change_id=change_id,
            client=client,
            body=body,
        )
    ).parsed
