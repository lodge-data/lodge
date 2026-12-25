from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_type_read import EntityTypeRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    project_id: UUID,
    include_operations: bool | Unset = True,
    include_deprecated: bool | Unset = False,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    params["include_operations"] = include_operations

    params["include_deprecated"] = include_deprecated

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/admin/entity-types",
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[EntityTypeRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = EntityTypeRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[EntityTypeRead]]:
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
    include_operations: bool | Unset = True,
    include_deprecated: bool | Unset = False,
) -> Response[HTTPValidationError | list[EntityTypeRead]]:
    """List

    Args:
        project_id (UUID):
        include_operations (bool | Unset):  Default: True.
        include_deprecated (bool | Unset): Include soft-deprecated types in the response. UIs
            default false to keep retired types out of the type-picker; admin governance views opt in.
            Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[EntityTypeRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_operations=include_operations,
        include_deprecated=include_deprecated,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_operations: bool | Unset = True,
    include_deprecated: bool | Unset = False,
) -> HTTPValidationError | list[EntityTypeRead] | None:
    """List

    Args:
        project_id (UUID):
        include_operations (bool | Unset):  Default: True.
        include_deprecated (bool | Unset): Include soft-deprecated types in the response. UIs
            default false to keep retired types out of the type-picker; admin governance views opt in.
            Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[EntityTypeRead]
    """

    return sync_detailed(
        client=client,
        project_id=project_id,
        include_operations=include_operations,
        include_deprecated=include_deprecated,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_operations: bool | Unset = True,
    include_deprecated: bool | Unset = False,
) -> Response[HTTPValidationError | list[EntityTypeRead]]:
    """List

    Args:
        project_id (UUID):
        include_operations (bool | Unset):  Default: True.
        include_deprecated (bool | Unset): Include soft-deprecated types in the response. UIs
            default false to keep retired types out of the type-picker; admin governance views opt in.
            Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[EntityTypeRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        include_operations=include_operations,
        include_deprecated=include_deprecated,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    project_id: UUID,
    include_operations: bool | Unset = True,
    include_deprecated: bool | Unset = False,
) -> HTTPValidationError | list[EntityTypeRead] | None:
    """List

    Args:
        project_id (UUID):
        include_operations (bool | Unset):  Default: True.
        include_deprecated (bool | Unset): Include soft-deprecated types in the response. UIs
            default false to keep retired types out of the type-picker; admin governance views opt in.
            Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[EntityTypeRead]
    """

    return (
        await asyncio_detailed(
            client=client,
            project_id=project_id,
            include_operations=include_operations,
            include_deprecated=include_deprecated,
        )
    ).parsed
