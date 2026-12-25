from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.relationship_detail import RelationshipDetail
from ...types import Response


def _get_kwargs(
    relationship_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/relationships/{relationship_id}".format(
            relationship_id=quote(str(relationship_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | RelationshipDetail | None:
    if response.status_code == 200:
        response_200 = RelationshipDetail.from_dict(response.json())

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
) -> Response[HTTPValidationError | RelationshipDetail]:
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
) -> Response[HTTPValidationError | RelationshipDetail]:
    """Get Relationship

     Get a relationship detail record with contribution and review history.

    Args:
        relationship_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | RelationshipDetail]
    """

    kwargs = _get_kwargs(
        relationship_id=relationship_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    relationship_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | RelationshipDetail | None:
    """Get Relationship

     Get a relationship detail record with contribution and review history.

    Args:
        relationship_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | RelationshipDetail
    """

    return sync_detailed(
        relationship_id=relationship_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    relationship_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | RelationshipDetail]:
    """Get Relationship

     Get a relationship detail record with contribution and review history.

    Args:
        relationship_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | RelationshipDetail]
    """

    kwargs = _get_kwargs(
        relationship_id=relationship_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    relationship_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | RelationshipDetail | None:
    """Get Relationship

     Get a relationship detail record with contribution and review history.

    Args:
        relationship_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | RelationshipDetail
    """

    return (
        await asyncio_detailed(
            relationship_id=relationship_id,
            client=client,
        )
    ).parsed
