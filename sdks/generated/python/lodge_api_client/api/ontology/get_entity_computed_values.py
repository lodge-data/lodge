from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_computed_values import EntityComputedValues
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    entity_id: UUID,
    *,
    property_name: None | str | Unset = UNSET,
    include_rerun_parameters: bool | Unset = True,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_property_name: None | str | Unset
    if isinstance(property_name, Unset):
        json_property_name = UNSET
    else:
        json_property_name = property_name
    params["property_name"] = json_property_name

    params["include_rerun_parameters"] = include_rerun_parameters

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/entities/{entity_id}/computed-values".format(
            entity_id=quote(str(entity_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityComputedValues | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityComputedValues.from_dict(response.json())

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
) -> Response[EntityComputedValues | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    property_name: None | str | Unset = UNSET,
    include_rerun_parameters: bool | Unset = True,
) -> Response[EntityComputedValues | HTTPValidationError]:
    """Get Entity Computed Values

     Name each computed property value of an entity and whether it is stale.

    A value is computed when an operation run or a pipeline step wrote it and
    it is still the value in force. It is stale when an input that run read
    has changed since: a property value, the input's valid time, or the input
    itself is gone. Each changed input is named with what changed, and each
    value carries what to run again to refresh it. Input properties the
    caller may not read are counted, not named.

    Args:
        entity_id (UUID):
        property_name (None | str | Unset):
        include_rerun_parameters (bool | Unset):  Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityComputedValues | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        property_name=property_name,
        include_rerun_parameters=include_rerun_parameters,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    property_name: None | str | Unset = UNSET,
    include_rerun_parameters: bool | Unset = True,
) -> EntityComputedValues | HTTPValidationError | None:
    """Get Entity Computed Values

     Name each computed property value of an entity and whether it is stale.

    A value is computed when an operation run or a pipeline step wrote it and
    it is still the value in force. It is stale when an input that run read
    has changed since: a property value, the input's valid time, or the input
    itself is gone. Each changed input is named with what changed, and each
    value carries what to run again to refresh it. Input properties the
    caller may not read are counted, not named.

    Args:
        entity_id (UUID):
        property_name (None | str | Unset):
        include_rerun_parameters (bool | Unset):  Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityComputedValues | HTTPValidationError
    """

    return sync_detailed(
        entity_id=entity_id,
        client=client,
        property_name=property_name,
        include_rerun_parameters=include_rerun_parameters,
    ).parsed


async def asyncio_detailed(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    property_name: None | str | Unset = UNSET,
    include_rerun_parameters: bool | Unset = True,
) -> Response[EntityComputedValues | HTTPValidationError]:
    """Get Entity Computed Values

     Name each computed property value of an entity and whether it is stale.

    A value is computed when an operation run or a pipeline step wrote it and
    it is still the value in force. It is stale when an input that run read
    has changed since: a property value, the input's valid time, or the input
    itself is gone. Each changed input is named with what changed, and each
    value carries what to run again to refresh it. Input properties the
    caller may not read are counted, not named.

    Args:
        entity_id (UUID):
        property_name (None | str | Unset):
        include_rerun_parameters (bool | Unset):  Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityComputedValues | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        property_name=property_name,
        include_rerun_parameters=include_rerun_parameters,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    property_name: None | str | Unset = UNSET,
    include_rerun_parameters: bool | Unset = True,
) -> EntityComputedValues | HTTPValidationError | None:
    """Get Entity Computed Values

     Name each computed property value of an entity and whether it is stale.

    A value is computed when an operation run or a pipeline step wrote it and
    it is still the value in force. It is stale when an input that run read
    has changed since: a property value, the input's valid time, or the input
    itself is gone. Each changed input is named with what changed, and each
    value carries what to run again to refresh it. Input properties the
    caller may not read are counted, not named.

    Args:
        entity_id (UUID):
        property_name (None | str | Unset):
        include_rerun_parameters (bool | Unset):  Default: True.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityComputedValues | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            entity_id=entity_id,
            client=client,
            property_name=property_name,
            include_rerun_parameters=include_rerun_parameters,
        )
    ).parsed
