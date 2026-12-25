from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.project_branch_merge_run_read import ProjectBranchMergeRunRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    branch_id: UUID,
    *,
    confirm_committed: bool | Unset = False,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["confirm_committed"] = confirm_committed

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "delete",
        "url": "/api/admin/pipelines/branches/{branch_id}".format(
            branch_id=quote(str(branch_id), safe=""),
        ),
        "params": params,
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
    confirm_committed: bool | Unset = False,
) -> Response[HTTPValidationError | ProjectBranchMergeRunRead]:
    """Delete Project Branch

     Queue a recoverable branch deletion; poll the returned branch run.

    Args:
        branch_id (UUID):
        confirm_committed (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchMergeRunRead]
    """

    kwargs = _get_kwargs(
        branch_id=branch_id,
        confirm_committed=confirm_committed,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
    confirm_committed: bool | Unset = False,
) -> HTTPValidationError | ProjectBranchMergeRunRead | None:
    """Delete Project Branch

     Queue a recoverable branch deletion; poll the returned branch run.

    Args:
        branch_id (UUID):
        confirm_committed (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ProjectBranchMergeRunRead
    """

    return sync_detailed(
        branch_id=branch_id,
        client=client,
        confirm_committed=confirm_committed,
    ).parsed


async def asyncio_detailed(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
    confirm_committed: bool | Unset = False,
) -> Response[HTTPValidationError | ProjectBranchMergeRunRead]:
    """Delete Project Branch

     Queue a recoverable branch deletion; poll the returned branch run.

    Args:
        branch_id (UUID):
        confirm_committed (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ProjectBranchMergeRunRead]
    """

    kwargs = _get_kwargs(
        branch_id=branch_id,
        confirm_committed=confirm_committed,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    branch_id: UUID,
    *,
    client: AuthenticatedClient,
    confirm_committed: bool | Unset = False,
) -> HTTPValidationError | ProjectBranchMergeRunRead | None:
    """Delete Project Branch

     Queue a recoverable branch deletion; poll the returned branch run.

    Args:
        branch_id (UUID):
        confirm_committed (bool | Unset):  Default: False.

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
            confirm_committed=confirm_committed,
        )
    ).parsed
