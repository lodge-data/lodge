from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_profile_batch_request import EntityProfileBatchRequest
from ...models.entity_profile_batch_response import EntityProfileBatchResponse
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    *,
    body: EntityProfileBatchRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/entities/profiles/batch",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityProfileBatchResponse | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityProfileBatchResponse.from_dict(response.json())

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
) -> Response[EntityProfileBatchResponse | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: EntityProfileBatchRequest,
) -> Response[EntityProfileBatchResponse | HTTPValidationError]:
    """Update many entity profiles

     Update display names, summaries, aliases, or properties of up to 500 entities.

    The response is 200 with one result per item, in request order: a missing,
    unreadable, denied, or invalid item reports its own status and error and
    never blocks the others. A malformed request body, a duplicate entity id, or
    more than 500 items is rejected whole with 422.

    Facts that change over time (a location, an occupation, a status, an
    affiliation) are dated, never one flat value. Properties marked temporal on
    the type, or already recorded as dated history on the type's entities, take
    dated values whose valid_from is when the fact began (not observed_at, when
    the source was read: a valid_from equal to observed_at is refused). Write dated values as
    `{"value": ..., "valid_from": "...", "valid_to": "..."}` (or a list of them)
    or through the insert_entity_timeseries_observations operation; an item
    with a flat value for one fails with 422 and the others still apply. Links to
    other records are relationships with valid_from/valid_to
    (create_relationship), not text properties.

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
        body (EntityProfileBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityProfileBatchResponse | HTTPValidationError]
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
    body: EntityProfileBatchRequest,
) -> EntityProfileBatchResponse | HTTPValidationError | None:
    """Update many entity profiles

     Update display names, summaries, aliases, or properties of up to 500 entities.

    The response is 200 with one result per item, in request order: a missing,
    unreadable, denied, or invalid item reports its own status and error and
    never blocks the others. A malformed request body, a duplicate entity id, or
    more than 500 items is rejected whole with 422.

    Facts that change over time (a location, an occupation, a status, an
    affiliation) are dated, never one flat value. Properties marked temporal on
    the type, or already recorded as dated history on the type's entities, take
    dated values whose valid_from is when the fact began (not observed_at, when
    the source was read: a valid_from equal to observed_at is refused). Write dated values as
    `{"value": ..., "valid_from": "...", "valid_to": "..."}` (or a list of them)
    or through the insert_entity_timeseries_observations operation; an item
    with a flat value for one fails with 422 and the others still apply. Links to
    other records are relationships with valid_from/valid_to
    (create_relationship), not text properties.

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
        body (EntityProfileBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityProfileBatchResponse | HTTPValidationError
    """

    return sync_detailed(
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: EntityProfileBatchRequest,
) -> Response[EntityProfileBatchResponse | HTTPValidationError]:
    """Update many entity profiles

     Update display names, summaries, aliases, or properties of up to 500 entities.

    The response is 200 with one result per item, in request order: a missing,
    unreadable, denied, or invalid item reports its own status and error and
    never blocks the others. A malformed request body, a duplicate entity id, or
    more than 500 items is rejected whole with 422.

    Facts that change over time (a location, an occupation, a status, an
    affiliation) are dated, never one flat value. Properties marked temporal on
    the type, or already recorded as dated history on the type's entities, take
    dated values whose valid_from is when the fact began (not observed_at, when
    the source was read: a valid_from equal to observed_at is refused). Write dated values as
    `{"value": ..., "valid_from": "...", "valid_to": "..."}` (or a list of them)
    or through the insert_entity_timeseries_observations operation; an item
    with a flat value for one fails with 422 and the others still apply. Links to
    other records are relationships with valid_from/valid_to
    (create_relationship), not text properties.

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
        body (EntityProfileBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityProfileBatchResponse | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: EntityProfileBatchRequest,
) -> EntityProfileBatchResponse | HTTPValidationError | None:
    """Update many entity profiles

     Update display names, summaries, aliases, or properties of up to 500 entities.

    The response is 200 with one result per item, in request order: a missing,
    unreadable, denied, or invalid item reports its own status and error and
    never blocks the others. A malformed request body, a duplicate entity id, or
    more than 500 items is rejected whole with 422.

    Facts that change over time (a location, an occupation, a status, an
    affiliation) are dated, never one flat value. Properties marked temporal on
    the type, or already recorded as dated history on the type's entities, take
    dated values whose valid_from is when the fact began (not observed_at, when
    the source was read: a valid_from equal to observed_at is refused). Write dated values as
    `{"value": ..., "valid_from": "...", "valid_to": "..."}` (or a list of them)
    or through the insert_entity_timeseries_observations operation; an item
    with a flat value for one fails with 422 and the others still apply. Links to
    other records are relationships with valid_from/valid_to
    (create_relationship), not text properties.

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
        body (EntityProfileBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityProfileBatchResponse | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
        )
    ).parsed
