from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.config_spec import ConfigSpec
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    connector_type: str,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/connectors/types/{connector_type}".format(
            connector_type=quote(str(connector_type), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> ConfigSpec | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = ConfigSpec.from_dict(response.json())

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
) -> Response[ConfigSpec | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    connector_type: str,
    *,
    client: AuthenticatedClient,
) -> Response[ConfigSpec | HTTPValidationError]:
    """Get Connector Type

     Return a single source's ConfigSpec by `connector_type`.

    Args:
        connector_type (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ConfigSpec | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        connector_type=connector_type,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    connector_type: str,
    *,
    client: AuthenticatedClient,
) -> ConfigSpec | HTTPValidationError | None:
    """Get Connector Type

     Return a single source's ConfigSpec by `connector_type`.

    Args:
        connector_type (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ConfigSpec | HTTPValidationError
    """

    return sync_detailed(
        connector_type=connector_type,
        client=client,
    ).parsed


async def asyncio_detailed(
    connector_type: str,
    *,
    client: AuthenticatedClient,
) -> Response[ConfigSpec | HTTPValidationError]:
    """Get Connector Type

     Return a single source's ConfigSpec by `connector_type`.

    Args:
        connector_type (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ConfigSpec | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        connector_type=connector_type,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    connector_type: str,
    *,
    client: AuthenticatedClient,
) -> ConfigSpec | HTTPValidationError | None:
    """Get Connector Type

     Return a single source's ConfigSpec by `connector_type`.

    Args:
        connector_type (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ConfigSpec | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            connector_type=connector_type,
            client=client,
        )
    ).parsed
