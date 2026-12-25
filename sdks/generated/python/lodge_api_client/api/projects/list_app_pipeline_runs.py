from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.app_pipeline_run_read import AppPipelineRunRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    active: bool | Unset = False,
    limit: int | Unset = 10,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["active"] = active

    params["limit"] = limit

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/pipeline-runs".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[AppPipelineRunRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = AppPipelineRunRead.from_dict(response_200_item_data)

            response_200.append(response_200_item)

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
) -> Response[HTTPValidationError | list[AppPipelineRunRead]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    active: bool | Unset = False,
    limit: int | Unset = 10,
) -> Response[HTTPValidationError | list[AppPipelineRunRead]]:
    """List App Pipeline Runs

     The caller's own app-trigger runs in this project, newest first.

    An app that reloads mid-run has lost the run id it was polling; this lets it find
    the run again. Only runs this caller started through an approved app trigger, on a
    definition they can still read, are listed.

    Args:
        project_id (UUID):
        active (bool | Unset): Only runs that have not finished. Default: False.
        limit (int | Unset):  Default: 10.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[AppPipelineRunRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        active=active,
        limit=limit,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    active: bool | Unset = False,
    limit: int | Unset = 10,
) -> HTTPValidationError | list[AppPipelineRunRead] | None:
    """List App Pipeline Runs

     The caller's own app-trigger runs in this project, newest first.

    An app that reloads mid-run has lost the run id it was polling; this lets it find
    the run again. Only runs this caller started through an approved app trigger, on a
    definition they can still read, are listed.

    Args:
        project_id (UUID):
        active (bool | Unset): Only runs that have not finished. Default: False.
        limit (int | Unset):  Default: 10.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[AppPipelineRunRead]
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        active=active,
        limit=limit,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    active: bool | Unset = False,
    limit: int | Unset = 10,
) -> Response[HTTPValidationError | list[AppPipelineRunRead]]:
    """List App Pipeline Runs

     The caller's own app-trigger runs in this project, newest first.

    An app that reloads mid-run has lost the run id it was polling; this lets it find
    the run again. Only runs this caller started through an approved app trigger, on a
    definition they can still read, are listed.

    Args:
        project_id (UUID):
        active (bool | Unset): Only runs that have not finished. Default: False.
        limit (int | Unset):  Default: 10.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[AppPipelineRunRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        active=active,
        limit=limit,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    active: bool | Unset = False,
    limit: int | Unset = 10,
) -> HTTPValidationError | list[AppPipelineRunRead] | None:
    """List App Pipeline Runs

     The caller's own app-trigger runs in this project, newest first.

    An app that reloads mid-run has lost the run id it was polling; this lets it find
    the run again. Only runs this caller started through an approved app trigger, on a
    definition they can still read, are listed.

    Args:
        project_id (UUID):
        active (bool | Unset): Only runs that have not finished. Default: False.
        limit (int | Unset):  Default: 10.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[AppPipelineRunRead]
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            active=active,
            limit=limit,
        )
    ).parsed
