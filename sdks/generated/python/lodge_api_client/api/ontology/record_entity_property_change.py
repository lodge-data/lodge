from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_property_change import EntityPropertyChange
from ...models.entity_property_change_recorded import EntityPropertyChangeRecorded
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    entity_id: UUID,
    property_name: str,
    *,
    body: EntityPropertyChange,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/entities/{entity_id}/properties/{property_name}/changes".format(
            entity_id=quote(str(entity_id), safe=""),
            property_name=quote(str(property_name), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityPropertyChangeRecorded | HTTPValidationError | None:
    if response.status_code == 201:
        response_201 = EntityPropertyChangeRecorded.from_dict(response.json())

        return response_201

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[EntityPropertyChangeRecorded | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: EntityPropertyChange,
) -> Response[EntityPropertyChangeRecorded | HTTPValidationError]:
    """Record Entity Property Change

     Record that a property's value changed over time, keeping the old value.

    Use this when a record's value is no longer true because the fact changed
    (someone moved, took a new job, a status moved on), not because it was
    wrong; a wrong value is corrected with update_entity_profile and the
    property named in `corrects`. In one transaction: the property becomes
    time-varying on the entity's type if it is not already (which needs
    permission to edit the ontology schema), the current value is kept in the
    entity's history (from previous_since to changed_on, or as holding just
    before changed_on), and the new value is written dated from changed_on.
    The entity must hold a current value to change; for a value it never had,
    write a dated value directly. An entity the caller may not read answers
    404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        property_name (str):
        body (EntityPropertyChange):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityPropertyChangeRecorded | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        property_name=property_name,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: EntityPropertyChange,
) -> EntityPropertyChangeRecorded | HTTPValidationError | None:
    """Record Entity Property Change

     Record that a property's value changed over time, keeping the old value.

    Use this when a record's value is no longer true because the fact changed
    (someone moved, took a new job, a status moved on), not because it was
    wrong; a wrong value is corrected with update_entity_profile and the
    property named in `corrects`. In one transaction: the property becomes
    time-varying on the entity's type if it is not already (which needs
    permission to edit the ontology schema), the current value is kept in the
    entity's history (from previous_since to changed_on, or as holding just
    before changed_on), and the new value is written dated from changed_on.
    The entity must hold a current value to change; for a value it never had,
    write a dated value directly. An entity the caller may not read answers
    404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        property_name (str):
        body (EntityPropertyChange):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityPropertyChangeRecorded | HTTPValidationError
    """

    return sync_detailed(
        entity_id=entity_id,
        property_name=property_name,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: EntityPropertyChange,
) -> Response[EntityPropertyChangeRecorded | HTTPValidationError]:
    """Record Entity Property Change

     Record that a property's value changed over time, keeping the old value.

    Use this when a record's value is no longer true because the fact changed
    (someone moved, took a new job, a status moved on), not because it was
    wrong; a wrong value is corrected with update_entity_profile and the
    property named in `corrects`. In one transaction: the property becomes
    time-varying on the entity's type if it is not already (which needs
    permission to edit the ontology schema), the current value is kept in the
    entity's history (from previous_since to changed_on, or as holding just
    before changed_on), and the new value is written dated from changed_on.
    The entity must hold a current value to change; for a value it never had,
    write a dated value directly. An entity the caller may not read answers
    404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        property_name (str):
        body (EntityPropertyChange):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityPropertyChangeRecorded | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        property_name=property_name,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: EntityPropertyChange,
) -> EntityPropertyChangeRecorded | HTTPValidationError | None:
    """Record Entity Property Change

     Record that a property's value changed over time, keeping the old value.

    Use this when a record's value is no longer true because the fact changed
    (someone moved, took a new job, a status moved on), not because it was
    wrong; a wrong value is corrected with update_entity_profile and the
    property named in `corrects`. In one transaction: the property becomes
    time-varying on the entity's type if it is not already (which needs
    permission to edit the ontology schema), the current value is kept in the
    entity's history (from previous_since to changed_on, or as holding just
    before changed_on), and the new value is written dated from changed_on.
    The entity must hold a current value to change; for a value it never had,
    write a dated value directly. An entity the caller may not read answers
    404, exactly as a missing one does.

    Args:
        entity_id (UUID):
        property_name (str):
        body (EntityPropertyChange):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityPropertyChangeRecorded | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            entity_id=entity_id,
            property_name=property_name,
            client=client,
            body=body,
        )
    ).parsed
