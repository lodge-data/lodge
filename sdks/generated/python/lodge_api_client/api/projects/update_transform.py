from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.transform_read import TransformRead
from ...models.transform_update import TransformUpdate
from ...types import UNSET, Response, Unset


def _get_kwargs(
    transform_id: UUID,
    *,
    body: TransformUpdate,
    if_match_version: int | None | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    params: dict[str, Any] = {}

    json_if_match_version: int | None | Unset
    if isinstance(if_match_version, Unset):
        json_if_match_version = UNSET
    else:
        json_if_match_version = if_match_version
    params["if_match_version"] = json_if_match_version

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/transforms/{transform_id}".format(
            transform_id=quote(str(transform_id), safe=""),
        ),
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TransformRead | None:
    if response.status_code == 200:
        response_200 = TransformRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | TransformRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    transform_id: UUID,
    *,
    client: AuthenticatedClient,
    body: TransformUpdate,
    if_match_version: int | None | Unset = UNSET,
) -> Response[HTTPValidationError | TransformRead]:
    """Update Transform

     Edit a transform's code, inputs, name or schedule in place.

    Its output table, pipeline steps and mappings stay as they are; the next run
    writes the new result. On a branch, editing a Main transform makes a branch copy
    with a new id. Read ``warnings`` in the response: Python code that does not return
    ``__lodge_row_sources`` breaks source tracing for every value it produces.

    Args:
        transform_id (UUID):
        if_match_version (int | None | Unset): Optimistic concurrency: pass the version you
            observed on the GET. If the row's current version doesn't match, the PATCH is rejected
            with 409.
        body (TransformUpdate): Partial-update payload.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TransformRead]
    """

    kwargs = _get_kwargs(
        transform_id=transform_id,
        body=body,
        if_match_version=if_match_version,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    transform_id: UUID,
    *,
    client: AuthenticatedClient,
    body: TransformUpdate,
    if_match_version: int | None | Unset = UNSET,
) -> HTTPValidationError | TransformRead | None:
    """Update Transform

     Edit a transform's code, inputs, name or schedule in place.

    Its output table, pipeline steps and mappings stay as they are; the next run
    writes the new result. On a branch, editing a Main transform makes a branch copy
    with a new id. Read ``warnings`` in the response: Python code that does not return
    ``__lodge_row_sources`` breaks source tracing for every value it produces.

    Args:
        transform_id (UUID):
        if_match_version (int | None | Unset): Optimistic concurrency: pass the version you
            observed on the GET. If the row's current version doesn't match, the PATCH is rejected
            with 409.
        body (TransformUpdate): Partial-update payload.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TransformRead
    """

    return sync_detailed(
        transform_id=transform_id,
        client=client,
        body=body,
        if_match_version=if_match_version,
    ).parsed


async def asyncio_detailed(
    transform_id: UUID,
    *,
    client: AuthenticatedClient,
    body: TransformUpdate,
    if_match_version: int | None | Unset = UNSET,
) -> Response[HTTPValidationError | TransformRead]:
    """Update Transform

     Edit a transform's code, inputs, name or schedule in place.

    Its output table, pipeline steps and mappings stay as they are; the next run
    writes the new result. On a branch, editing a Main transform makes a branch copy
    with a new id. Read ``warnings`` in the response: Python code that does not return
    ``__lodge_row_sources`` breaks source tracing for every value it produces.

    Args:
        transform_id (UUID):
        if_match_version (int | None | Unset): Optimistic concurrency: pass the version you
            observed on the GET. If the row's current version doesn't match, the PATCH is rejected
            with 409.
        body (TransformUpdate): Partial-update payload.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TransformRead]
    """

    kwargs = _get_kwargs(
        transform_id=transform_id,
        body=body,
        if_match_version=if_match_version,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    transform_id: UUID,
    *,
    client: AuthenticatedClient,
    body: TransformUpdate,
    if_match_version: int | None | Unset = UNSET,
) -> HTTPValidationError | TransformRead | None:
    """Update Transform

     Edit a transform's code, inputs, name or schedule in place.

    Its output table, pipeline steps and mappings stay as they are; the next run
    writes the new result. On a branch, editing a Main transform makes a branch copy
    with a new id. Read ``warnings`` in the response: Python code that does not return
    ``__lodge_row_sources`` breaks source tracing for every value it produces.

    Args:
        transform_id (UUID):
        if_match_version (int | None | Unset): Optimistic concurrency: pass the version you
            observed on the GET. If the row's current version doesn't match, the PATCH is rejected
            with 409.
        body (TransformUpdate): Partial-update payload.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TransformRead
    """

    return (
        await asyncio_detailed(
            transform_id=transform_id,
            client=client,
            body=body,
            if_match_version=if_match_version,
        )
    ).parsed
