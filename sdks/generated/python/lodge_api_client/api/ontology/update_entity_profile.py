from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.current_entity_profile_edit import CurrentEntityProfileEdit
from ...models.entity_profile import EntityProfile
from ...models.entity_profile_update import EntityProfileUpdate
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    entity_id: UUID,
    *,
    body: EntityProfileUpdate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/ontology/entities/{entity_id}/profile".format(
            entity_id=quote(str(entity_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> CurrentEntityProfileEdit | EntityProfile | HTTPValidationError | None:
    if response.status_code == 200:

        def _parse_response_200(data: object) -> CurrentEntityProfileEdit | EntityProfile:
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                componentsschemas_entity_profile_edit_response_type_0 = EntityProfile.from_dict(data)

                return componentsschemas_entity_profile_edit_response_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            if not isinstance(data, dict):
                raise TypeError()
            componentsschemas_entity_profile_edit_response_type_1 = CurrentEntityProfileEdit.from_dict(data)

            return componentsschemas_entity_profile_edit_response_type_1

        response_200 = _parse_response_200(response.json())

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
) -> Response[CurrentEntityProfileEdit | EntityProfile | HTTPValidationError]:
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
    body: EntityProfileUpdate,
) -> Response[CurrentEntityProfileEdit | EntityProfile | HTTPValidationError]:
    """Update an entity's profile

     Update an entity's display name, summary, aliases, or properties.

    An entity the caller may not read answers 404, exactly as a missing one does.

    Facts that change over time (a location, an occupation, a status, an
    affiliation) are dated, never one flat value. Properties marked temporal on
    the type, or already recorded as dated history on the type's entities, take
    dated values whose valid_from is when the fact began (not observed_at, when
    the source was read: a valid_from equal to observed_at is refused). Write dated values as
    `{"value": ..., "valid_from": "...", "valid_to": "..."}` (or a list of them)
    or through the insert_entity_timeseries_observations operation; a flat
    value is refused with 422. Links to other records are relationships with
    valid_from/valid_to (create_relationship), not text properties. `stored`
    reports what landed as properties and what as dated observations; `hints`
    flags text values that name another record.

    Values are checked against each declared property type: unambiguous values are
    normalized (numeric strings to numbers, true/false to booleans, dates to ISO 8601,
    geometry to WKT) and anything else is refused with 422. A property the type does
    not declare is refused: declare it first (update_entity_type), stating whether it
    changes over time. A name an active spreadsheet mapping writes onto the type, or
    one the edited record already holds, is not new and is accepted.

    A flat value that would replace a different value the entity already holds
    is refused with 422 unless the property is listed in `corrects`: list it when
    the old value was a mistake. When the fact changed over time, make the
    property temporal and write the new value dated instead, so the old one is
    kept as history.

    Args:
        entity_id (UUID):
        body (EntityProfileUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[CurrentEntityProfileEdit | EntityProfile | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityProfileUpdate,
) -> CurrentEntityProfileEdit | EntityProfile | HTTPValidationError | None:
    """Update an entity's profile

     Update an entity's display name, summary, aliases, or properties.

    An entity the caller may not read answers 404, exactly as a missing one does.

    Facts that change over time (a location, an occupation, a status, an
    affiliation) are dated, never one flat value. Properties marked temporal on
    the type, or already recorded as dated history on the type's entities, take
    dated values whose valid_from is when the fact began (not observed_at, when
    the source was read: a valid_from equal to observed_at is refused). Write dated values as
    `{"value": ..., "valid_from": "...", "valid_to": "..."}` (or a list of them)
    or through the insert_entity_timeseries_observations operation; a flat
    value is refused with 422. Links to other records are relationships with
    valid_from/valid_to (create_relationship), not text properties. `stored`
    reports what landed as properties and what as dated observations; `hints`
    flags text values that name another record.

    Values are checked against each declared property type: unambiguous values are
    normalized (numeric strings to numbers, true/false to booleans, dates to ISO 8601,
    geometry to WKT) and anything else is refused with 422. A property the type does
    not declare is refused: declare it first (update_entity_type), stating whether it
    changes over time. A name an active spreadsheet mapping writes onto the type, or
    one the edited record already holds, is not new and is accepted.

    A flat value that would replace a different value the entity already holds
    is refused with 422 unless the property is listed in `corrects`: list it when
    the old value was a mistake. When the fact changed over time, make the
    property temporal and write the new value dated instead, so the old one is
    kept as history.

    Args:
        entity_id (UUID):
        body (EntityProfileUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        CurrentEntityProfileEdit | EntityProfile | HTTPValidationError
    """

    return sync_detailed(
        entity_id=entity_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityProfileUpdate,
) -> Response[CurrentEntityProfileEdit | EntityProfile | HTTPValidationError]:
    """Update an entity's profile

     Update an entity's display name, summary, aliases, or properties.

    An entity the caller may not read answers 404, exactly as a missing one does.

    Facts that change over time (a location, an occupation, a status, an
    affiliation) are dated, never one flat value. Properties marked temporal on
    the type, or already recorded as dated history on the type's entities, take
    dated values whose valid_from is when the fact began (not observed_at, when
    the source was read: a valid_from equal to observed_at is refused). Write dated values as
    `{"value": ..., "valid_from": "...", "valid_to": "..."}` (or a list of them)
    or through the insert_entity_timeseries_observations operation; a flat
    value is refused with 422. Links to other records are relationships with
    valid_from/valid_to (create_relationship), not text properties. `stored`
    reports what landed as properties and what as dated observations; `hints`
    flags text values that name another record.

    Values are checked against each declared property type: unambiguous values are
    normalized (numeric strings to numbers, true/false to booleans, dates to ISO 8601,
    geometry to WKT) and anything else is refused with 422. A property the type does
    not declare is refused: declare it first (update_entity_type), stating whether it
    changes over time. A name an active spreadsheet mapping writes onto the type, or
    one the edited record already holds, is not new and is accepted.

    A flat value that would replace a different value the entity already holds
    is refused with 422 unless the property is listed in `corrects`: list it when
    the old value was a mistake. When the fact changed over time, make the
    property temporal and write the new value dated instead, so the old one is
    kept as history.

    Args:
        entity_id (UUID):
        body (EntityProfileUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[CurrentEntityProfileEdit | EntityProfile | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    entity_id: UUID,
    *,
    client: AuthenticatedClient,
    body: EntityProfileUpdate,
) -> CurrentEntityProfileEdit | EntityProfile | HTTPValidationError | None:
    """Update an entity's profile

     Update an entity's display name, summary, aliases, or properties.

    An entity the caller may not read answers 404, exactly as a missing one does.

    Facts that change over time (a location, an occupation, a status, an
    affiliation) are dated, never one flat value. Properties marked temporal on
    the type, or already recorded as dated history on the type's entities, take
    dated values whose valid_from is when the fact began (not observed_at, when
    the source was read: a valid_from equal to observed_at is refused). Write dated values as
    `{"value": ..., "valid_from": "...", "valid_to": "..."}` (or a list of them)
    or through the insert_entity_timeseries_observations operation; a flat
    value is refused with 422. Links to other records are relationships with
    valid_from/valid_to (create_relationship), not text properties. `stored`
    reports what landed as properties and what as dated observations; `hints`
    flags text values that name another record.

    Values are checked against each declared property type: unambiguous values are
    normalized (numeric strings to numbers, true/false to booleans, dates to ISO 8601,
    geometry to WKT) and anything else is refused with 422. A property the type does
    not declare is refused: declare it first (update_entity_type), stating whether it
    changes over time. A name an active spreadsheet mapping writes onto the type, or
    one the edited record already holds, is not new and is accepted.

    A flat value that would replace a different value the entity already holds
    is refused with 422 unless the property is listed in `corrects`: list it when
    the old value was a mistake. When the fact changed over time, make the
    property temporal and write the new value dated instead, so the old one is
    kept as history.

    Args:
        entity_id (UUID):
        body (EntityProfileUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        CurrentEntityProfileEdit | EntityProfile | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            entity_id=entity_id,
            client=client,
            body=body,
        )
    ).parsed
