from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.create_entity_response_409 import CreateEntityResponse409
from ...models.entity_create_request import EntityCreateRequest
from ...models.entity_write_result import EntityWriteResult
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    *,
    body: EntityCreateRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/entities",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> CreateEntityResponse409 | EntityWriteResult | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityWriteResult.from_dict(response.json())

        return response_200

    if response.status_code == 201:
        response_201 = EntityWriteResult.from_dict(response.json())

        return response_201

    if response.status_code == 409:
        response_409 = CreateEntityResponse409.from_dict(response.json())

        return response_409

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[CreateEntityResponse409 | EntityWriteResult | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: EntityCreateRequest,
) -> Response[CreateEntityResponse409 | EntityWriteResult | HTTPValidationError]:
    """Create an entity

     Create a project ontology entity, or return the one its identifiers name.

    With `identifiers`, the create is idempotent per entity type and branch: a
    re-run returns the existing entity with 200 and `created: false`, without
    changing it. Patch the entity's profile to update it. Without identifiers, a
    name that matches an existing entity of the type (ignoring case) is refused
    with 409 naming it: update that one, or pass identifiers for a different
    real-world entity with the same name.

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

    Args:
        body (EntityCreateRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[CreateEntityResponse409 | EntityWriteResult | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: EntityCreateRequest,
) -> CreateEntityResponse409 | EntityWriteResult | HTTPValidationError | None:
    """Create an entity

     Create a project ontology entity, or return the one its identifiers name.

    With `identifiers`, the create is idempotent per entity type and branch: a
    re-run returns the existing entity with 200 and `created: false`, without
    changing it. Patch the entity's profile to update it. Without identifiers, a
    name that matches an existing entity of the type (ignoring case) is refused
    with 409 naming it: update that one, or pass identifiers for a different
    real-world entity with the same name.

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

    Args:
        body (EntityCreateRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        CreateEntityResponse409 | EntityWriteResult | HTTPValidationError
    """

    return sync_detailed(
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: EntityCreateRequest,
) -> Response[CreateEntityResponse409 | EntityWriteResult | HTTPValidationError]:
    """Create an entity

     Create a project ontology entity, or return the one its identifiers name.

    With `identifiers`, the create is idempotent per entity type and branch: a
    re-run returns the existing entity with 200 and `created: false`, without
    changing it. Patch the entity's profile to update it. Without identifiers, a
    name that matches an existing entity of the type (ignoring case) is refused
    with 409 naming it: update that one, or pass identifiers for a different
    real-world entity with the same name.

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

    Args:
        body (EntityCreateRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[CreateEntityResponse409 | EntityWriteResult | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: EntityCreateRequest,
) -> CreateEntityResponse409 | EntityWriteResult | HTTPValidationError | None:
    """Create an entity

     Create a project ontology entity, or return the one its identifiers name.

    With `identifiers`, the create is idempotent per entity type and branch: a
    re-run returns the existing entity with 200 and `created: false`, without
    changing it. Patch the entity's profile to update it. Without identifiers, a
    name that matches an existing entity of the type (ignoring case) is refused
    with 409 naming it: update that one, or pass identifiers for a different
    real-world entity with the same name.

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

    Args:
        body (EntityCreateRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        CreateEntityResponse409 | EntityWriteResult | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
        )
    ).parsed
