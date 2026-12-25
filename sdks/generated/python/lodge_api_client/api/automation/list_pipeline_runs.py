from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.managed_pipeline_run_read import ManagedPipelineRunRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    project_id: None | Unset | UUID = UNSET,
    definition_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 50,
    include_details: bool | Unset = True,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_branch_id, Unset):
        headers["X-Lodge-Branch-Id"] = x_lodge_branch_id

    params: dict[str, Any] = {}

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    elif isinstance(project_id, UUID):
        json_project_id = str(project_id)
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    json_definition_id: None | str | Unset
    if isinstance(definition_id, Unset):
        json_definition_id = UNSET
    elif isinstance(definition_id, UUID):
        json_definition_id = str(definition_id)
    else:
        json_definition_id = definition_id
    params["definition_id"] = json_definition_id

    params["limit"] = limit

    params["include_details"] = include_details

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/admin/pipelines/runs",
        "params": params,
    }

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[ManagedPipelineRunRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = ManagedPipelineRunRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[ManagedPipelineRunRead]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    definition_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 50,
    include_details: bool | Unset = True,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[ManagedPipelineRunRead]]:
    """List Runs

     List run records in the selected environment.

    Run history is an exact branch namespace. Main and sibling branches never
    expose one another's execution state.

    Args:
        project_id (None | Unset | UUID):
        definition_id (None | Unset | UUID):
        limit (int | Unset):  Default: 50.
        include_details (bool | Unset):  Default: True.
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ManagedPipelineRunRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        definition_id=definition_id,
        limit=limit,
        include_details=include_details,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    definition_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 50,
    include_details: bool | Unset = True,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[ManagedPipelineRunRead] | None:
    """List Runs

     List run records in the selected environment.

    Run history is an exact branch namespace. Main and sibling branches never
    expose one another's execution state.

    Args:
        project_id (None | Unset | UUID):
        definition_id (None | Unset | UUID):
        limit (int | Unset):  Default: 50.
        include_details (bool | Unset):  Default: True.
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ManagedPipelineRunRead]
    """

    return sync_detailed(
        client=client,
        project_id=project_id,
        definition_id=definition_id,
        limit=limit,
        include_details=include_details,
        x_lodge_branch_id=x_lodge_branch_id,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    definition_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 50,
    include_details: bool | Unset = True,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[ManagedPipelineRunRead]]:
    """List Runs

     List run records in the selected environment.

    Run history is an exact branch namespace. Main and sibling branches never
    expose one another's execution state.

    Args:
        project_id (None | Unset | UUID):
        definition_id (None | Unset | UUID):
        limit (int | Unset):  Default: 50.
        include_details (bool | Unset):  Default: True.
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ManagedPipelineRunRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        definition_id=definition_id,
        limit=limit,
        include_details=include_details,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
    definition_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 50,
    include_details: bool | Unset = True,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[ManagedPipelineRunRead] | None:
    """List Runs

     List run records in the selected environment.

    Run history is an exact branch namespace. Main and sibling branches never
    expose one another's execution state.

    Args:
        project_id (None | Unset | UUID):
        definition_id (None | Unset | UUID):
        limit (int | Unset):  Default: 50.
        include_details (bool | Unset):  Default: True.
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ManagedPipelineRunRead]
    """

    return (
        await asyncio_detailed(
            client=client,
            project_id=project_id,
            definition_id=definition_id,
            limit=limit,
            include_details=include_details,
            x_lodge_branch_id=x_lodge_branch_id,
        )
    ).parsed
