from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.public_app_manifest import PublicAppManifest
from ...types import Response


def _get_kwargs(
    token: str,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}".format(
            token=quote(str(token), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | HTTPValidationError | PublicAppManifest | None:
    if response.status_code == 200:
        response_200 = PublicAppManifest.from_dict(response.json())

        return response_200

    if response.status_code == 401:
        response_401 = cast(Any, None)
        return response_401

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[Any | HTTPValidationError | PublicAppManifest]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    token: str,
    *,
    client: AuthenticatedClient | Client,
) -> Response[Any | HTTPValidationError | PublicAppManifest]:
    """Public App Manifest

     What a hosted app runs. Any unusable link is a 404; a signed-in app's
    link without a valid end-user token is a 401 naming where to sign in.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError | PublicAppManifest]
    """

    kwargs = _get_kwargs(
        token=token,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    token: str,
    *,
    client: AuthenticatedClient | Client,
) -> Any | HTTPValidationError | PublicAppManifest | None:
    """Public App Manifest

     What a hosted app runs. Any unusable link is a 404; a signed-in app's
    link without a valid end-user token is a 401 naming where to sign in.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError | PublicAppManifest
    """

    return sync_detailed(
        token=token,
        client=client,
    ).parsed


async def asyncio_detailed(
    token: str,
    *,
    client: AuthenticatedClient | Client,
) -> Response[Any | HTTPValidationError | PublicAppManifest]:
    """Public App Manifest

     What a hosted app runs. Any unusable link is a 404; a signed-in app's
    link without a valid end-user token is a 401 naming where to sign in.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError | PublicAppManifest]
    """

    kwargs = _get_kwargs(
        token=token,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    *,
    client: AuthenticatedClient | Client,
) -> Any | HTTPValidationError | PublicAppManifest | None:
    """Public App Manifest

     What a hosted app runs. Any unusable link is a 404; a signed-in app's
    link without a valid end-user token is a 401 naming where to sign in.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError | PublicAppManifest
    """

    return (
        await asyncio_detailed(
            token=token,
            client=client,
        )
    ).parsed
