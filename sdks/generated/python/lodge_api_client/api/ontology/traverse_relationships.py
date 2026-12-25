from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.relationship_traversal import RelationshipTraversal
from ...models.relationship_traverse_request import RelationshipTraverseRequest
from ...types import UNSET, Response


def _get_kwargs(
    *,
    body: RelationshipTraverseRequest,
    project_id: UUID,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/relationships/traverse",
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | RelationshipTraversal | None:
    if response.status_code == 200:
        response_200 = RelationshipTraversal.from_dict(response.json())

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
) -> Response[HTTPValidationError | RelationshipTraversal]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: RelationshipTraverseRequest,
    project_id: UUID,
) -> Response[HTTPValidationError | RelationshipTraversal]:
    """Traverse Relationships

     Walk relationships outward from start entities, transitively, in one request.

    Each depth is one set-wise read, so the cost follows the depth and not the
    number of entities reached. Every edge and entity passes the checks the
    relationship batch applies; an edge with an endpoint the caller cannot see is
    never returned and never counted, and `truncated` is decided only over edges
    the caller can see. A relationship is returned once however many paths reach
    it, and a cycle is walked once.

    Args:
        project_id (UUID):
        body (RelationshipTraverseRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | RelationshipTraversal]
    """

    kwargs = _get_kwargs(
        body=body,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: RelationshipTraverseRequest,
    project_id: UUID,
) -> HTTPValidationError | RelationshipTraversal | None:
    """Traverse Relationships

     Walk relationships outward from start entities, transitively, in one request.

    Each depth is one set-wise read, so the cost follows the depth and not the
    number of entities reached. Every edge and entity passes the checks the
    relationship batch applies; an edge with an endpoint the caller cannot see is
    never returned and never counted, and `truncated` is decided only over edges
    the caller can see. A relationship is returned once however many paths reach
    it, and a cycle is walked once.

    Args:
        project_id (UUID):
        body (RelationshipTraverseRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | RelationshipTraversal
    """

    return sync_detailed(
        client=client,
        body=body,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: RelationshipTraverseRequest,
    project_id: UUID,
) -> Response[HTTPValidationError | RelationshipTraversal]:
    """Traverse Relationships

     Walk relationships outward from start entities, transitively, in one request.

    Each depth is one set-wise read, so the cost follows the depth and not the
    number of entities reached. Every edge and entity passes the checks the
    relationship batch applies; an edge with an endpoint the caller cannot see is
    never returned and never counted, and `truncated` is decided only over edges
    the caller can see. A relationship is returned once however many paths reach
    it, and a cycle is walked once.

    Args:
        project_id (UUID):
        body (RelationshipTraverseRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | RelationshipTraversal]
    """

    kwargs = _get_kwargs(
        body=body,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: RelationshipTraverseRequest,
    project_id: UUID,
) -> HTTPValidationError | RelationshipTraversal | None:
    """Traverse Relationships

     Walk relationships outward from start entities, transitively, in one request.

    Each depth is one set-wise read, so the cost follows the depth and not the
    number of entities reached. Every edge and entity passes the checks the
    relationship batch applies; an edge with an endpoint the caller cannot see is
    never returned and never counted, and `truncated` is decided only over edges
    the caller can see. A relationship is returned once however many paths reach
    it, and a cycle is walked once.

    Args:
        project_id (UUID):
        body (RelationshipTraverseRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | RelationshipTraversal
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            project_id=project_id,
        )
    ).parsed
