from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_computed_values import EntityComputedValues
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    token: str,
    entity_id: UUID,
    *,
    property_name: None | str | Unset = UNSET,
    project_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_property_name: None | str | Unset
    if isinstance(property_name, Unset):
        json_property_name = UNSET
    else:
        json_property_name = property_name
    params["property_name"] = json_property_name

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}/ontology/entities/{entity_id}/computed-values".format(
            token=quote(str(token), safe=""),
            entity_id=quote(str(entity_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | EntityComputedValues | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityComputedValues.from_dict(response.json())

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
) -> Response[Any | EntityComputedValues | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    property_name: None | str | Unset = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | EntityComputedValues | HTTPValidationError]:
    """Public App Entity Computed Values

     Name each computed property value of an entity and whether it is stale.

    A value is computed when an operation run or a pipeline step wrote it and
    it is still the value in force. It is stale when an input that run read
    has changed since: a property value, the input's valid time, or the input
    itself is gone. Each changed input is named with what changed, and each
    value carries what to run again to refresh it. Input properties the
    caller may not read are counted, not named.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        property_name (None | str | Unset):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EntityComputedValues | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_id=entity_id,
        property_name=property_name,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    property_name: None | str | Unset = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Any | EntityComputedValues | HTTPValidationError | None:
    """Public App Entity Computed Values

     Name each computed property value of an entity and whether it is stale.

    A value is computed when an operation run or a pipeline step wrote it and
    it is still the value in force. It is stale when an input that run read
    has changed since: a property value, the input's valid time, or the input
    itself is gone. Each changed input is named with what changed, and each
    value carries what to run again to refresh it. Input properties the
    caller may not read are counted, not named.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        property_name (None | str | Unset):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EntityComputedValues | HTTPValidationError
    """

    return sync_detailed(
        token=token,
        entity_id=entity_id,
        client=client,
        property_name=property_name,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    property_name: None | str | Unset = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | EntityComputedValues | HTTPValidationError]:
    """Public App Entity Computed Values

     Name each computed property value of an entity and whether it is stale.

    A value is computed when an operation run or a pipeline step wrote it and
    it is still the value in force. It is stale when an input that run read
    has changed since: a property value, the input's valid time, or the input
    itself is gone. Each changed input is named with what changed, and each
    value carries what to run again to refresh it. Input properties the
    caller may not read are counted, not named.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        property_name (None | str | Unset):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EntityComputedValues | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_id=entity_id,
        property_name=property_name,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    property_name: None | str | Unset = UNSET,
    project_id: None | str | Unset = UNSET,
) -> Any | EntityComputedValues | HTTPValidationError | None:
    """Public App Entity Computed Values

     Name each computed property value of an entity and whether it is stale.

    A value is computed when an operation run or a pipeline step wrote it and
    it is still the value in force. It is stale when an input that run read
    has changed since: a property value, the input's valid time, or the input
    itself is gone. Each changed input is named with what changed, and each
    value carries what to run again to refresh it. Input properties the
    caller may not read are counted, not named.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        property_name (None | str | Unset):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EntityComputedValues | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            token=token,
            entity_id=entity_id,
            client=client,
            property_name=property_name,
            project_id=project_id,
        )
    ).parsed
