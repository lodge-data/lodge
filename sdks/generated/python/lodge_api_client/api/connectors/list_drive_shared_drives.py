from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.shared_drive_page import SharedDrivePage
from ...types import UNSET, Response, Unset


def _get_kwargs(
    connector_id: UUID,
    *,
    page_token: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_page_token: None | str | Unset
    if isinstance(page_token, Unset):
        json_page_token = UNSET
    else:
        json_page_token = page_token
    params["page_token"] = json_page_token

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/connectors/{connector_id}/drive/shared-drives".format(
            connector_id=quote(str(connector_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | SharedDrivePage | None:
    if response.status_code == 200:
        response_200 = SharedDrivePage.from_dict(response.json())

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
) -> Response[HTTPValidationError | SharedDrivePage]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    page_token: None | str | Unset = UNSET,
) -> Response[HTTPValidationError | SharedDrivePage]:
    """List Drive Shared Drives

     Enumerate shared drives the connector's credentials can access.

    Args:
        connector_id (UUID):
        page_token (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SharedDrivePage]
    """

    kwargs = _get_kwargs(
        connector_id=connector_id,
        page_token=page_token,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    page_token: None | str | Unset = UNSET,
) -> HTTPValidationError | SharedDrivePage | None:
    """List Drive Shared Drives

     Enumerate shared drives the connector's credentials can access.

    Args:
        connector_id (UUID):
        page_token (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SharedDrivePage
    """

    return sync_detailed(
        connector_id=connector_id,
        client=client,
        page_token=page_token,
    ).parsed


async def asyncio_detailed(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    page_token: None | str | Unset = UNSET,
) -> Response[HTTPValidationError | SharedDrivePage]:
    """List Drive Shared Drives

     Enumerate shared drives the connector's credentials can access.

    Args:
        connector_id (UUID):
        page_token (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | SharedDrivePage]
    """

    kwargs = _get_kwargs(
        connector_id=connector_id,
        page_token=page_token,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    page_token: None | str | Unset = UNSET,
) -> HTTPValidationError | SharedDrivePage | None:
    """List Drive Shared Drives

     Enumerate shared drives the connector's credentials can access.

    Args:
        connector_id (UUID):
        page_token (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | SharedDrivePage
    """

    return (
        await asyncio_detailed(
            connector_id=connector_id,
            client=client,
            page_token=page_token,
        )
    ).parsed
