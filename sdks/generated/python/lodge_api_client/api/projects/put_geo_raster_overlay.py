from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.geo_image_overlay_read import GeoImageOverlayRead
from ...models.geo_raster_overlay_from_file import GeoRasterOverlayFromFile
from ...models.graph_layer import GraphLayer
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    overlay_id: str,
    *,
    body: GeoRasterOverlayFromFile,
    layer: GraphLayer | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    params: dict[str, Any] = {}

    json_layer: str | Unset = UNSET
    if not isinstance(layer, Unset):
        json_layer = layer.value

    params["layer"] = json_layer

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "put",
        "url": "/api/network/geo/overlays/{project_id}/{overlay_id}".format(
            project_id=quote(str(project_id), safe=""),
            overlay_id=quote(str(overlay_id), safe=""),
        ),
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> GeoImageOverlayRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = GeoImageOverlayRead.from_dict(response.json())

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
) -> Response[GeoImageOverlayRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    overlay_id: str,
    *,
    client: AuthenticatedClient,
    body: GeoRasterOverlayFromFile,
    layer: GraphLayer | Unset = UNSET,
) -> Response[GeoImageOverlayRead | HTTPValidationError]:
    """Put Geo Raster Overlay

     Create or replace the overlay ``overlay_id`` from a project file.

    This is how an analysis publishes its output raster: a function or an
    operation writes the image as a project file, and this names it.

    Args:
        project_id (UUID):
        overlay_id (str):
        layer (GraphLayer | Unset):
        body (GeoRasterOverlayFromFile): Publish an overlay from a file the project already holds.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[GeoImageOverlayRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        overlay_id=overlay_id,
        body=body,
        layer=layer,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    overlay_id: str,
    *,
    client: AuthenticatedClient,
    body: GeoRasterOverlayFromFile,
    layer: GraphLayer | Unset = UNSET,
) -> GeoImageOverlayRead | HTTPValidationError | None:
    """Put Geo Raster Overlay

     Create or replace the overlay ``overlay_id`` from a project file.

    This is how an analysis publishes its output raster: a function or an
    operation writes the image as a project file, and this names it.

    Args:
        project_id (UUID):
        overlay_id (str):
        layer (GraphLayer | Unset):
        body (GeoRasterOverlayFromFile): Publish an overlay from a file the project already holds.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        GeoImageOverlayRead | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        overlay_id=overlay_id,
        client=client,
        body=body,
        layer=layer,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    overlay_id: str,
    *,
    client: AuthenticatedClient,
    body: GeoRasterOverlayFromFile,
    layer: GraphLayer | Unset = UNSET,
) -> Response[GeoImageOverlayRead | HTTPValidationError]:
    """Put Geo Raster Overlay

     Create or replace the overlay ``overlay_id`` from a project file.

    This is how an analysis publishes its output raster: a function or an
    operation writes the image as a project file, and this names it.

    Args:
        project_id (UUID):
        overlay_id (str):
        layer (GraphLayer | Unset):
        body (GeoRasterOverlayFromFile): Publish an overlay from a file the project already holds.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[GeoImageOverlayRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        overlay_id=overlay_id,
        body=body,
        layer=layer,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    overlay_id: str,
    *,
    client: AuthenticatedClient,
    body: GeoRasterOverlayFromFile,
    layer: GraphLayer | Unset = UNSET,
) -> GeoImageOverlayRead | HTTPValidationError | None:
    """Put Geo Raster Overlay

     Create or replace the overlay ``overlay_id`` from a project file.

    This is how an analysis publishes its output raster: a function or an
    operation writes the image as a project file, and this names it.

    Args:
        project_id (UUID):
        overlay_id (str):
        layer (GraphLayer | Unset):
        body (GeoRasterOverlayFromFile): Publish an overlay from a file the project already holds.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        GeoImageOverlayRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            overlay_id=overlay_id,
            client=client,
            body=body,
            layer=layer,
        )
    ).parsed
