from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.intake_mapping import IntakeMapping
from ...types import Response


def _get_kwargs() -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/machine-intake/default-mapping",
    }

    return _kwargs


def _parse_response(*, client: AuthenticatedClient | Client, response: httpx.Response) -> IntakeMapping | None:
    if response.status_code == 200:
        response_200 = IntakeMapping.from_dict(response.json())

        return response_200

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(*, client: AuthenticatedClient | Client, response: httpx.Response) -> Response[IntakeMapping]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
) -> Response[IntakeMapping]:
    """Default Mapping

     The stream mapping a new machine telemetry connector starts from: Sparkplug
    machine state and telemetry plus MES work order, production and quality events.
    Copy it into the connector's ``mapping`` config and edit it.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[IntakeMapping]
    """

    kwargs = _get_kwargs()

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
) -> IntakeMapping | None:
    """Default Mapping

     The stream mapping a new machine telemetry connector starts from: Sparkplug
    machine state and telemetry plus MES work order, production and quality events.
    Copy it into the connector's ``mapping`` config and edit it.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        IntakeMapping
    """

    return sync_detailed(
        client=client,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
) -> Response[IntakeMapping]:
    """Default Mapping

     The stream mapping a new machine telemetry connector starts from: Sparkplug
    machine state and telemetry plus MES work order, production and quality events.
    Copy it into the connector's ``mapping`` config and edit it.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[IntakeMapping]
    """

    kwargs = _get_kwargs()

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
) -> IntakeMapping | None:
    """Default Mapping

     The stream mapping a new machine telemetry connector starts from: Sparkplug
    machine state and telemetry plus MES work order, production and quality events.
    Copy it into the connector's ``mapping`` config and edit it.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        IntakeMapping
    """

    return (
        await asyncio_detailed(
            client=client,
        )
    ).parsed
