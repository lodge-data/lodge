from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.asset_kind import AssetKind
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response


def _get_kwargs(
    project_id: UUID,
    *,
    asset_kind: AssetKind,
    asset_id: UUID,
    label: str,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_asset_kind = asset_kind.value
    params["asset_kind"] = json_asset_kind

    json_asset_id = str(asset_id)
    params["asset_id"] = json_asset_id

    params["label"] = label

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "delete",
        "url": "/api/projects/{project_id}/tags".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | HTTPValidationError | None:
    if response.status_code == 204:
        response_204 = cast(Any, None)
        return response_204

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[Any | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    asset_kind: AssetKind,
    asset_id: UUID,
    label: str,
) -> Response[Any | HTTPValidationError]:
    """Delete Tag By Label

     Remove one tag by ``(asset_kind, asset_id, label)`` — the workspace
    UI's single-shot delete path. Collapses what was previously a
    lookup-then-delete round-trip into one request and eliminates the
    race where a freshly re-added label could be accidentally removed.
    Returns 204 whether or not the label was actually present — delete
    is idempotent from the client's perspective.

    Args:
        project_id (UUID):
        asset_kind (AssetKind): Canonical discriminator for every addressable asset type.

            The string values are the stable identifiers used in polymorphic
            columns, API payloads, and URLs. Never rename a value — add a new
            member and migrate.
        asset_id (UUID):
        label (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        label=label,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    asset_kind: AssetKind,
    asset_id: UUID,
    label: str,
) -> Any | HTTPValidationError | None:
    """Delete Tag By Label

     Remove one tag by ``(asset_kind, asset_id, label)`` — the workspace
    UI's single-shot delete path. Collapses what was previously a
    lookup-then-delete round-trip into one request and eliminates the
    race where a freshly re-added label could be accidentally removed.
    Returns 204 whether or not the label was actually present — delete
    is idempotent from the client's perspective.

    Args:
        project_id (UUID):
        asset_kind (AssetKind): Canonical discriminator for every addressable asset type.

            The string values are the stable identifiers used in polymorphic
            columns, API payloads, and URLs. Never rename a value — add a new
            member and migrate.
        asset_id (UUID):
        label (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        asset_kind=asset_kind,
        asset_id=asset_id,
        label=label,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    asset_kind: AssetKind,
    asset_id: UUID,
    label: str,
) -> Response[Any | HTTPValidationError]:
    """Delete Tag By Label

     Remove one tag by ``(asset_kind, asset_id, label)`` — the workspace
    UI's single-shot delete path. Collapses what was previously a
    lookup-then-delete round-trip into one request and eliminates the
    race where a freshly re-added label could be accidentally removed.
    Returns 204 whether or not the label was actually present — delete
    is idempotent from the client's perspective.

    Args:
        project_id (UUID):
        asset_kind (AssetKind): Canonical discriminator for every addressable asset type.

            The string values are the stable identifiers used in polymorphic
            columns, API payloads, and URLs. Never rename a value — add a new
            member and migrate.
        asset_id (UUID):
        label (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        label=label,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    asset_kind: AssetKind,
    asset_id: UUID,
    label: str,
) -> Any | HTTPValidationError | None:
    """Delete Tag By Label

     Remove one tag by ``(asset_kind, asset_id, label)`` — the workspace
    UI's single-shot delete path. Collapses what was previously a
    lookup-then-delete round-trip into one request and eliminates the
    race where a freshly re-added label could be accidentally removed.
    Returns 204 whether or not the label was actually present — delete
    is idempotent from the client's perspective.

    Args:
        project_id (UUID):
        asset_kind (AssetKind): Canonical discriminator for every addressable asset type.

            The string values are the stable identifiers used in polymorphic
            columns, API payloads, and URLs. Never rename a value — add a new
            member and migrate.
        asset_id (UUID):
        label (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            asset_kind=asset_kind,
            asset_id=asset_id,
            label=label,
        )
    ).parsed
