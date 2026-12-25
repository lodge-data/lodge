from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.model_release_read import ModelReleaseRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    model_id: UUID,
    *,
    available_only: bool | Unset = False,
    active_only: bool | Unset = False,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["available_only"] = available_only

    params["active_only"] = active_only

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/models/{model_id}/releases".format(
            model_id=quote(str(model_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[ModelReleaseRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = ModelReleaseRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[ModelReleaseRead]]:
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
    active_only: bool | Unset = False,
) -> Response[HTTPValidationError | list[ModelReleaseRead]]:
    """List Model Releases

    Args:
        model_id (UUID):
        available_only (bool | Unset):  Default: False.
        active_only (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ModelReleaseRead]]
    """

    kwargs = _get_kwargs(
        model_id=model_id,
        available_only=available_only,
        active_only=active_only,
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
    active_only: bool | Unset = False,
) -> HTTPValidationError | list[ModelReleaseRead] | None:
    """List Model Releases

    Args:
        model_id (UUID):
        available_only (bool | Unset):  Default: False.
        active_only (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ModelReleaseRead]
    """

    return sync_detailed(
        model_id=model_id,
        client=client,
        available_only=available_only,
        active_only=active_only,
    ).parsed


async def asyncio_detailed(
    model_id: UUID,
    *,
    client: AuthenticatedClient,
    available_only: bool | Unset = False,
    active_only: bool | Unset = False,
) -> Response[HTTPValidationError | list[ModelReleaseRead]]:
    """List Model Releases

    Args:
        model_id (UUID):
        available_only (bool | Unset):  Default: False.
        active_only (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[ModelReleaseRead]]
    """

    kwargs = _get_kwargs(
        model_id=model_id,
        available_only=available_only,
        active_only=active_only,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    model_id: UUID,
    *,
    client: AuthenticatedClient,
    available_only: bool | Unset = False,
    active_only: bool | Unset = False,
) -> HTTPValidationError | list[ModelReleaseRead] | None:
    """List Model Releases

    Args:
        model_id (UUID):
        available_only (bool | Unset):  Default: False.
        active_only (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[ModelReleaseRead]
    """

    return (
        await asyncio_detailed(
            model_id=model_id,
            client=client,
            available_only=available_only,
            active_only=active_only,
        )
    ).parsed
