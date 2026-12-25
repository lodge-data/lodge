from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.relationship_record import RelationshipRecord
from ...models.relationship_valid_interval_request import RelationshipValidIntervalRequest
from ...types import Response


def _get_kwargs(
    relationship_id: UUID,
    *,
    body: RelationshipValidIntervalRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/ontology/relationships/{relationship_id}/valid-interval".format(
            relationship_id=quote(str(relationship_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | RelationshipRecord | None:
    if response.status_code == 200:
        response_200 = RelationshipRecord.from_dict(response.json())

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
) -> Response[HTTPValidationError | RelationshipRecord]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    relationship_id: UUID,
    *,
    client: AuthenticatedClient,
    body: RelationshipValidIntervalRequest,
) -> Response[HTTPValidationError | RelationshipRecord]:
    """Update Relationship Valid Interval

     Set, correct, or clear the valid-time window on a relationship.

    The repair surface for intervals: a bound stamped from a bad source cell
    or a hand-asserted dated fact is fixed here without re-running the
    mapping that produced the edge. Full-replace semantics -- the request
    states the entire interval. An edge the caller may not read answers 404,
    exactly as a missing one does.

    Args:
        relationship_id (UUID):
        body (RelationshipValidIntervalRequest): Full-replace repair of an edge's valid-time
            window.

            Both fields are always applied exactly as given: the caller states the
            whole interval, so a wrongly-stamped bound can be corrected and a
            mistaken interval cleared (both None) without touching anything else.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | RelationshipRecord]
    """

    kwargs = _get_kwargs(
        relationship_id=relationship_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    relationship_id: UUID,
    *,
    client: AuthenticatedClient,
    body: RelationshipValidIntervalRequest,
) -> HTTPValidationError | RelationshipRecord | None:
    """Update Relationship Valid Interval

     Set, correct, or clear the valid-time window on a relationship.

    The repair surface for intervals: a bound stamped from a bad source cell
    or a hand-asserted dated fact is fixed here without re-running the
    mapping that produced the edge. Full-replace semantics -- the request
    states the entire interval. An edge the caller may not read answers 404,
    exactly as a missing one does.

    Args:
        relationship_id (UUID):
        body (RelationshipValidIntervalRequest): Full-replace repair of an edge's valid-time
            window.

            Both fields are always applied exactly as given: the caller states the
            whole interval, so a wrongly-stamped bound can be corrected and a
            mistaken interval cleared (both None) without touching anything else.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | RelationshipRecord
    """

    return sync_detailed(
        relationship_id=relationship_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    relationship_id: UUID,
    *,
    client: AuthenticatedClient,
    body: RelationshipValidIntervalRequest,
) -> Response[HTTPValidationError | RelationshipRecord]:
    """Update Relationship Valid Interval

     Set, correct, or clear the valid-time window on a relationship.

    The repair surface for intervals: a bound stamped from a bad source cell
    or a hand-asserted dated fact is fixed here without re-running the
    mapping that produced the edge. Full-replace semantics -- the request
    states the entire interval. An edge the caller may not read answers 404,
    exactly as a missing one does.

    Args:
        relationship_id (UUID):
        body (RelationshipValidIntervalRequest): Full-replace repair of an edge's valid-time
            window.

            Both fields are always applied exactly as given: the caller states the
            whole interval, so a wrongly-stamped bound can be corrected and a
            mistaken interval cleared (both None) without touching anything else.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | RelationshipRecord]
    """

    kwargs = _get_kwargs(
        relationship_id=relationship_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    relationship_id: UUID,
    *,
    client: AuthenticatedClient,
    body: RelationshipValidIntervalRequest,
) -> HTTPValidationError | RelationshipRecord | None:
    """Update Relationship Valid Interval

     Set, correct, or clear the valid-time window on a relationship.

    The repair surface for intervals: a bound stamped from a bad source cell
    or a hand-asserted dated fact is fixed here without re-running the
    mapping that produced the edge. Full-replace semantics -- the request
    states the entire interval. An edge the caller may not read answers 404,
    exactly as a missing one does.

    Args:
        relationship_id (UUID):
        body (RelationshipValidIntervalRequest): Full-replace repair of an edge's valid-time
            window.

            Both fields are always applied exactly as given: the caller states the
            whole interval, so a wrongly-stamped bound can be corrected and a
            mistaken interval cleared (both None) without touching anything else.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | RelationshipRecord
    """

    return (
        await asyncio_detailed(
            relationship_id=relationship_id,
            client=client,
            body=body,
        )
    ).parsed
