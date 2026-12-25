from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.asset_version_summary import AssetVersionSummary
from ...models.http_validation_error import HTTPValidationError
from ...models.snapshot_request import SnapshotRequest
from ...types import UNSET, Response, Unset


def _get_kwargs(
    table_id: UUID,
    *,
    body: None | SnapshotRequest | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/tables/{table_id}/versions".format(
            table_id=quote(str(table_id), safe=""),
        ),
    }

    if not isinstance(body, Unset):
        if isinstance(body, SnapshotRequest):
            _kwargs["json"] = body.to_dict()
        else:
            _kwargs["json"] = body

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AssetVersionSummary | HTTPValidationError | None:
    if response.status_code == 201:
        response_201 = AssetVersionSummary.from_dict(response.json())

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
) -> Response[AssetVersionSummary | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: None | SnapshotRequest | Unset = UNSET,
) -> Response[AssetVersionSummary | HTTPValidationError]:
    """Create Table Version

     Pin a manual snapshot of the datatable. Auto-snapshots also
    fire from the ingest path on upload/re-upload; this route
    lets operators label a specific state ("before schema merge").

    Args:
        table_id (UUID):
        body (None | SnapshotRequest | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AssetVersionSummary | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: None | SnapshotRequest | Unset = UNSET,
) -> AssetVersionSummary | HTTPValidationError | None:
    """Create Table Version

     Pin a manual snapshot of the datatable. Auto-snapshots also
    fire from the ingest path on upload/re-upload; this route
    lets operators label a specific state ("before schema merge").

    Args:
        table_id (UUID):
        body (None | SnapshotRequest | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AssetVersionSummary | HTTPValidationError
    """

    return sync_detailed(
        table_id=table_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: None | SnapshotRequest | Unset = UNSET,
) -> Response[AssetVersionSummary | HTTPValidationError]:
    """Create Table Version

     Pin a manual snapshot of the datatable. Auto-snapshots also
    fire from the ingest path on upload/re-upload; this route
    lets operators label a specific state ("before schema merge").

    Args:
        table_id (UUID):
        body (None | SnapshotRequest | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AssetVersionSummary | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    body: None | SnapshotRequest | Unset = UNSET,
) -> AssetVersionSummary | HTTPValidationError | None:
    """Create Table Version

     Pin a manual snapshot of the datatable. Auto-snapshots also
    fire from the ingest path on upload/re-upload; this route
    lets operators label a specific state ("before schema merge").

    Args:
        table_id (UUID):
        body (None | SnapshotRequest | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AssetVersionSummary | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            table_id=table_id,
            client=client,
            body=body,
        )
    ).parsed
