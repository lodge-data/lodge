from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.operation_run_read import OperationRunRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    project_id: UUID,
    status: None | str | Unset = UNSET,
    target_entity_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 100,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    json_status: None | str | Unset
    if isinstance(status, Unset):
        json_status = UNSET
    else:
        json_status = status
    params["status"] = json_status

    json_target_entity_id: None | str | Unset
    if isinstance(target_entity_id, Unset):
        json_target_entity_id = UNSET
    elif isinstance(target_entity_id, UUID):
        json_target_entity_id = str(target_entity_id)
    else:
        json_target_entity_id = target_entity_id
    params["target_entity_id"] = json_target_entity_id

    params["limit"] = limit

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/operation-runs",
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[OperationRunRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = OperationRunRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[OperationRunRead]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    status: None | str | Unset = UNSET,
    target_entity_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 100,
) -> Response[HTTPValidationError | list[OperationRunRead]]:
    """Get Operation Runs

    Args:
        project_id (UUID):
        status (None | str | Unset):
        target_entity_id (None | Unset | UUID):
        limit (int | Unset):  Default: 100.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[OperationRunRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        status=status,
        target_entity_id=target_entity_id,
        limit=limit,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    status: None | str | Unset = UNSET,
    target_entity_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 100,
) -> HTTPValidationError | list[OperationRunRead] | None:
    """Get Operation Runs

    Args:
        project_id (UUID):
        status (None | str | Unset):
        target_entity_id (None | Unset | UUID):
        limit (int | Unset):  Default: 100.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[OperationRunRead]
    """

    return sync_detailed(
        client=client,
        project_id=project_id,
        status=status,
        target_entity_id=target_entity_id,
        limit=limit,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    status: None | str | Unset = UNSET,
    target_entity_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 100,
) -> Response[HTTPValidationError | list[OperationRunRead]]:
    """Get Operation Runs

    Args:
        project_id (UUID):
        status (None | str | Unset):
        target_entity_id (None | Unset | UUID):
        limit (int | Unset):  Default: 100.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[OperationRunRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        status=status,
        target_entity_id=target_entity_id,
        limit=limit,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    status: None | str | Unset = UNSET,
    target_entity_id: None | Unset | UUID = UNSET,
    limit: int | Unset = 100,
) -> HTTPValidationError | list[OperationRunRead] | None:
    """Get Operation Runs

    Args:
        project_id (UUID):
        status (None | str | Unset):
        target_entity_id (None | Unset | UUID):
        limit (int | Unset):  Default: 100.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[OperationRunRead]
    """

    return (
        await asyncio_detailed(
            client=client,
            project_id=project_id,
            status=status,
            target_entity_id=target_entity_id,
            limit=limit,
        )
    ).parsed
