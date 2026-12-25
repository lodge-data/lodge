from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_resolution_contract_read import EntityResolutionContractRead
from ...models.entity_resolution_contract_update import EntityResolutionContractUpdate
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    contract_id: UUID,
    *,
    body: EntityResolutionContractUpdate,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_branch_id, Unset):
        headers["X-Lodge-Branch-Id"] = x_lodge_branch_id

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/admin/entity-resolution-contracts/{contract_id}".format(
            contract_id=quote(str(contract_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityResolutionContractRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityResolutionContractRead.from_dict(response.json())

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
) -> Response[EntityResolutionContractRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    contract_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityResolutionContractUpdate,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[EntityResolutionContractRead | HTTPValidationError]:
    """Patch Entity Resolution Contract

    Args:
        contract_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):
        body (EntityResolutionContractUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityResolutionContractRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        contract_id=contract_id,
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    contract_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityResolutionContractUpdate,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> EntityResolutionContractRead | HTTPValidationError | None:
    """Patch Entity Resolution Contract

    Args:
        contract_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):
        body (EntityResolutionContractUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityResolutionContractRead | HTTPValidationError
    """

    return sync_detailed(
        contract_id=contract_id,
        client=client,
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    ).parsed


async def asyncio_detailed(
    contract_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityResolutionContractUpdate,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[EntityResolutionContractRead | HTTPValidationError]:
    """Patch Entity Resolution Contract

    Args:
        contract_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):
        body (EntityResolutionContractUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityResolutionContractRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        contract_id=contract_id,
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    contract_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityResolutionContractUpdate,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> EntityResolutionContractRead | HTTPValidationError | None:
    """Patch Entity Resolution Contract

    Args:
        contract_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):
        body (EntityResolutionContractUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityResolutionContractRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            contract_id=contract_id,
            client=client,
            body=body,
            x_lodge_branch_id=x_lodge_branch_id,
        )
    ).parsed
