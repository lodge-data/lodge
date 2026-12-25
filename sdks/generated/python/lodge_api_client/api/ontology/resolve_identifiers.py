from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.identifier_resolve_request import IdentifierResolveRequest
from ...models.identifier_resolve_response import IdentifierResolveResponse
from ...types import UNSET, Response


def _get_kwargs(
    *,
    body: IdentifierResolveRequest,
    project_id: UUID,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/identifiers/resolve",
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | IdentifierResolveResponse | None:
    if response.status_code == 200:
        response_200 = IdentifierResolveResponse.from_dict(response.json())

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
) -> Response[HTTPValidationError | IdentifierResolveResponse]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: IdentifierResolveRequest,
    project_id: UUID,
) -> Response[HTTPValidationError | IdentifierResolveResponse]:
    """Resolve Identifiers

     Find the entities that answer to source identifiers, following merges.

    When identity resolution merges entities, the survivor keeps one value per
    identifier property, but records elsewhere may still name a merged member
    by its old identifier. This reads the identifier claims (every identifier
    each entity ever carried, revoked claims excluded) and follows the active
    revision's merges on the caller's branch to the entity that is live now.

    Answers come from identifier claims only; a property value that was never
    recorded as a claim in the namespace does not resolve. Every submitted
    value is returned. An identifier that names several live entities is
    `ambiguous` and reports all of them. Entities the caller cannot read are
    omitted, so a hidden entity cannot be probed for: its identifier is reported
    `unresolved` like any other without a match.

    Args:
        project_id (UUID):
        body (IdentifierResolveRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | IdentifierResolveResponse]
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
    body: IdentifierResolveRequest,
    project_id: UUID,
) -> HTTPValidationError | IdentifierResolveResponse | None:
    """Resolve Identifiers

     Find the entities that answer to source identifiers, following merges.

    When identity resolution merges entities, the survivor keeps one value per
    identifier property, but records elsewhere may still name a merged member
    by its old identifier. This reads the identifier claims (every identifier
    each entity ever carried, revoked claims excluded) and follows the active
    revision's merges on the caller's branch to the entity that is live now.

    Answers come from identifier claims only; a property value that was never
    recorded as a claim in the namespace does not resolve. Every submitted
    value is returned. An identifier that names several live entities is
    `ambiguous` and reports all of them. Entities the caller cannot read are
    omitted, so a hidden entity cannot be probed for: its identifier is reported
    `unresolved` like any other without a match.

    Args:
        project_id (UUID):
        body (IdentifierResolveRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | IdentifierResolveResponse
    """

    return sync_detailed(
        client=client,
        body=body,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: IdentifierResolveRequest,
    project_id: UUID,
) -> Response[HTTPValidationError | IdentifierResolveResponse]:
    """Resolve Identifiers

     Find the entities that answer to source identifiers, following merges.

    When identity resolution merges entities, the survivor keeps one value per
    identifier property, but records elsewhere may still name a merged member
    by its old identifier. This reads the identifier claims (every identifier
    each entity ever carried, revoked claims excluded) and follows the active
    revision's merges on the caller's branch to the entity that is live now.

    Answers come from identifier claims only; a property value that was never
    recorded as a claim in the namespace does not resolve. Every submitted
    value is returned. An identifier that names several live entities is
    `ambiguous` and reports all of them. Entities the caller cannot read are
    omitted, so a hidden entity cannot be probed for: its identifier is reported
    `unresolved` like any other without a match.

    Args:
        project_id (UUID):
        body (IdentifierResolveRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | IdentifierResolveResponse]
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
    body: IdentifierResolveRequest,
    project_id: UUID,
) -> HTTPValidationError | IdentifierResolveResponse | None:
    """Resolve Identifiers

     Find the entities that answer to source identifiers, following merges.

    When identity resolution merges entities, the survivor keeps one value per
    identifier property, but records elsewhere may still name a merged member
    by its old identifier. This reads the identifier claims (every identifier
    each entity ever carried, revoked claims excluded) and follows the active
    revision's merges on the caller's branch to the entity that is live now.

    Answers come from identifier claims only; a property value that was never
    recorded as a claim in the namespace does not resolve. Every submitted
    value is returned. An identifier that names several live entities is
    `ambiguous` and reports all of them. Entities the caller cannot read are
    omitted, so a hidden entity cannot be probed for: its identifier is reported
    `unresolved` like any other without a match.

    Args:
        project_id (UUID):
        body (IdentifierResolveRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | IdentifierResolveResponse
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            project_id=project_id,
        )
    ).parsed
