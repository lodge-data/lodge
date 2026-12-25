from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.geo_overlay_catalog import GeoOverlayCatalog
from ...models.graph_layer import GraphLayer
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    layer: GraphLayer | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_layer: str | Unset = UNSET
    if not isinstance(layer, Unset):
        json_layer = layer.value

    params["layer"] = json_layer

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/network/geo/overlays/{project_id}".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> GeoOverlayCatalog | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = GeoOverlayCatalog.from_dict(response.json())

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
) -> Response[GeoOverlayCatalog | HTTPValidationError]:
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
    layer: GraphLayer | Unset = UNSET,
) -> Response[GeoOverlayCatalog | HTTPValidationError]:
    """List Geo Overlays

     Every overlay this project's map can show: the deployment's tile
    overlays with the frames each currently has, then the project's own
    images the caller may read. An upstream index that cannot be read leaves
    that overlay out rather than failing the catalogue: the pane then offers
    what it can draw, and nothing else. A project overlay whose key matches a
    deployment overlay's id replaces it in this project.

    Args:
        project_id (UUID):
        layer (GraphLayer | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[GeoOverlayCatalog | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        layer=layer,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    layer: GraphLayer | Unset = UNSET,
) -> GeoOverlayCatalog | HTTPValidationError | None:
    """List Geo Overlays

     Every overlay this project's map can show: the deployment's tile
    overlays with the frames each currently has, then the project's own
    images the caller may read. An upstream index that cannot be read leaves
    that overlay out rather than failing the catalogue: the pane then offers
    what it can draw, and nothing else. A project overlay whose key matches a
    deployment overlay's id replaces it in this project.

    Args:
        project_id (UUID):
        layer (GraphLayer | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        GeoOverlayCatalog | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        layer=layer,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    layer: GraphLayer | Unset = UNSET,
) -> Response[GeoOverlayCatalog | HTTPValidationError]:
    """List Geo Overlays

     Every overlay this project's map can show: the deployment's tile
    overlays with the frames each currently has, then the project's own
    images the caller may read. An upstream index that cannot be read leaves
    that overlay out rather than failing the catalogue: the pane then offers
    what it can draw, and nothing else. A project overlay whose key matches a
    deployment overlay's id replaces it in this project.

    Args:
        project_id (UUID):
        layer (GraphLayer | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[GeoOverlayCatalog | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        layer=layer,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    layer: GraphLayer | Unset = UNSET,
) -> GeoOverlayCatalog | HTTPValidationError | None:
    """List Geo Overlays

     Every overlay this project's map can show: the deployment's tile
    overlays with the frames each currently has, then the project's own
    images the caller may read. An upstream index that cannot be read leaves
    that overlay out rather than failing the catalogue: the pane then offers
    what it can draw, and nothing else. A project overlay whose key matches a
    deployment overlay's id replaces it in this project.

    Args:
        project_id (UUID):
        layer (GraphLayer | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        GeoOverlayCatalog | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            layer=layer,
        )
    ).parsed
