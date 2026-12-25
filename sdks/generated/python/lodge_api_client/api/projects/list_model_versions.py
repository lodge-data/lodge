from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.model_version_read import ModelVersionRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    model_id: UUID,
    *,
    available_only: bool | Unset = False,
    limit: int | None | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["available_only"] = available_only

    json_limit: int | None | Unset
    if isinstance(limit, Unset):
        json_limit = UNSET
    else:
        json_limit = limit
    params["limit"] = json_limit

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/models/{model_id}/versions".format(
            model_id=quote(str(model_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[ModelVersionRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = ModelVersionRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[ModelVersionRead]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    model_id: UUID,
    *,
    client: AuthenticatedClient,
    available_only: bool | Unset = False,
    limit: int | None | Unset = UNSET,
) -> Response[HTTPValidationError | list[ModelVersionRead]]:
    """List Model Versions

    Args:
        model_id (UUID):
        available_only (bool | Unset):  Default: False.
        limit (int | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ModelVersionRead]]
    """

    kwargs = _get_kwargs(
        model_id=model_id,
        available_only=available_only,
        limit=limit,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    model_id: UUID,
    *,
    client: AuthenticatedClient,
    available_only: bool | Unset = False,
    limit: int | None | Unset = UNSET,
) -> HTTPValidationError | list[ModelVersionRead] | None:
    """List Model Versions

    Args:
        model_id (UUID):
        available_only (bool | Unset):  Default: False.
        limit (int | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ModelVersionRead]
    """

    return sync_detailed(
        model_id=model_id,
        client=client,
        available_only=available_only,
        limit=limit,
    ).parsed


async def asyncio_detailed(
    model_id: UUID,
    *,
    client: AuthenticatedClient,
    available_only: bool | Unset = False,
    limit: int | None | Unset = UNSET,
) -> Response[HTTPValidationError | list[ModelVersionRead]]:
    """List Model Versions

    Args:
        model_id (UUID):
        available_only (bool | Unset):  Default: False.
        limit (int | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ModelVersionRead]]
    """

    kwargs = _get_kwargs(
        model_id=model_id,
        available_only=available_only,
        limit=limit,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    model_id: UUID,
    *,
    client: AuthenticatedClient,
    available_only: bool | Unset = False,
    limit: int | None | Unset = UNSET,
) -> HTTPValidationError | list[ModelVersionRead] | None:
    """List Model Versions

    Args:
        model_id (UUID):
        available_only (bool | Unset):  Default: False.
        limit (int | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ModelVersionRead]
    """

    return (
        await asyncio_detailed(
            model_id=model_id,
            client=client,
            available_only=available_only,
            limit=limit,
        )
    ).parsed
