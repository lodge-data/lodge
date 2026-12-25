from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_batch import EntityBatch
from ...models.entity_batch_request import EntityBatchRequest
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response


def _get_kwargs(
    *,
    body: EntityBatchRequest,
    project_id: UUID,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    params: dict[str, Any] = {}

    json_project_id = str(project_id)
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/entities/batch",
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityBatch | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EntityBatch.from_dict(response.json())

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
) -> Response[EntityBatch | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: EntityBatchRequest,
    project_id: UUID,
) -> Response[EntityBatch | HTTPValidationError]:
    """Batch Entities

     Rows for up to 1,000 entities by id, in request order, and what every id resolved to.

    `refs` has one entry per requested id: `live`, `redirect` (merged away; the
    survivor's row is in `items`), `tombstone` (deleted, with its reason) or
    `not_found`. An id the caller cannot see is `not_found`, the same answer as
    an id that never existed, so a batch cannot probe for hidden entities.

    Args:
        project_id (UUID):
        body (EntityBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityBatch | HTTPValidationError]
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
    body: EntityBatchRequest,
    project_id: UUID,
) -> EntityBatch | HTTPValidationError | None:
    """Batch Entities

     Rows for up to 1,000 entities by id, in request order, and what every id resolved to.

    `refs` has one entry per requested id: `live`, `redirect` (merged away; the
    survivor's row is in `items`), `tombstone` (deleted, with its reason) or
    `not_found`. An id the caller cannot see is `not_found`, the same answer as
    an id that never existed, so a batch cannot probe for hidden entities.

    Args:
        project_id (UUID):
        body (EntityBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityBatch | HTTPValidationError
    """

    return sync_detailed(
        client=client,
        body=body,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: EntityBatchRequest,
    project_id: UUID,
) -> Response[EntityBatch | HTTPValidationError]:
    """Batch Entities

     Rows for up to 1,000 entities by id, in request order, and what every id resolved to.

    `refs` has one entry per requested id: `live`, `redirect` (merged away; the
    survivor's row is in `items`), `tombstone` (deleted, with its reason) or
    `not_found`. An id the caller cannot see is `not_found`, the same answer as
    an id that never existed, so a batch cannot probe for hidden entities.

    Args:
        project_id (UUID):
        body (EntityBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityBatch | HTTPValidationError]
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
    body: EntityBatchRequest,
    project_id: UUID,
) -> EntityBatch | HTTPValidationError | None:
    """Batch Entities

     Rows for up to 1,000 entities by id, in request order, and what every id resolved to.

    `refs` has one entry per requested id: `live`, `redirect` (merged away; the
    survivor's row is in `items`), `tombstone` (deleted, with its reason) or
    `not_found`. An id the caller cannot see is `not_found`, the same answer as
    an id that never existed, so a batch cannot probe for hidden entities.

    Args:
        project_id (UUID):
        body (EntityBatchRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityBatch | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            project_id=project_id,
        )
    ).parsed
