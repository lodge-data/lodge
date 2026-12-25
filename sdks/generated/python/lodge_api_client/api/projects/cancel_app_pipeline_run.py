from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.app_pipeline_cancel_read import AppPipelineCancelRead
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    project_id: UUID,
    run_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/pipeline-runs/{run_id}/cancel".format(
            project_id=quote(str(project_id), safe=""),
            run_id=quote(str(run_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AppPipelineCancelRead | HTTPValidationError | None:
    if response.status_code == 202:
        response_202 = AppPipelineCancelRead.from_dict(response.json())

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
) -> Response[AppPipelineCancelRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    run_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[AppPipelineCancelRead | HTTPValidationError]:
    """Cancel App Pipeline Run

    Args:
        project_id (UUID):
        run_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppPipelineCancelRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        run_id=run_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    run_id: UUID,
    *,
    client: AuthenticatedClient,
) -> AppPipelineCancelRead | HTTPValidationError | None:
    """Cancel App Pipeline Run

    Args:
        project_id (UUID):
        run_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppPipelineCancelRead | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        run_id=run_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    run_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[AppPipelineCancelRead | HTTPValidationError]:
    """Cancel App Pipeline Run

    Args:
        project_id (UUID):
        run_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppPipelineCancelRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        run_id=run_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    run_id: UUID,
    *,
    client: AuthenticatedClient,
) -> AppPipelineCancelRead | HTTPValidationError | None:
    """Cancel App Pipeline Run

    Args:
        project_id (UUID):
        run_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppPipelineCancelRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            run_id=run_id,
            client=client,
        )
    ).parsed
