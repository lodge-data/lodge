from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.transform_create import TransformCreate
from ...models.transform_read import TransformRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    body: TransformCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_library_folder, Unset):
        headers["X-Lodge-Library-Folder"] = x_lodge_library_folder

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/transforms",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TransformRead | None:
    if response.status_code == 201:
        response_201 = TransformRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | TransformRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: TransformCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[HTTPValidationError | TransformRead]:
    """Create Transform

     Author a SQL or Python transform in a project.

    A Python transform must return a ``__lodge_row_sources`` column: for each output
    row, a JSON list of the input rows it was built from,
    ``[{"input": "<input name>", "row_id": "<that row's __row_id>"}]``. Without it no
    value built from the output can be traced to its source, and the response's
    ``warnings`` says so. SQL is traced for you.

    ``kind`` is ``sql`` or ``python``. ``inputs`` names each input table:
    ``[{"name": "machines", "kind": "datatable", "id": "<table id>"}]``; SQL reads
    an input by its ``name``. To run it in a pipeline, add a ``transform_run`` step
    whose config carries this transform's ``transform_id`` with
    ``update_pipeline_definition``. On a live pipeline a SQL transform reads only the
    rows its first input gained since the last window and appends its result.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (TransformCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TransformRead]
    """

    kwargs = _get_kwargs(
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: TransformCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> HTTPValidationError | TransformRead | None:
    """Create Transform

     Author a SQL or Python transform in a project.

    A Python transform must return a ``__lodge_row_sources`` column: for each output
    row, a JSON list of the input rows it was built from,
    ``[{"input": "<input name>", "row_id": "<that row's __row_id>"}]``. Without it no
    value built from the output can be traced to its source, and the response's
    ``warnings`` says so. SQL is traced for you.

    ``kind`` is ``sql`` or ``python``. ``inputs`` names each input table:
    ``[{"name": "machines", "kind": "datatable", "id": "<table id>"}]``; SQL reads
    an input by its ``name``. To run it in a pipeline, add a ``transform_run`` step
    whose config carries this transform's ``transform_id`` with
    ``update_pipeline_definition``. On a live pipeline a SQL transform reads only the
    rows its first input gained since the last window and appends its result.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (TransformCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TransformRead
    """

    return sync_detailed(
        client=client,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: TransformCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[HTTPValidationError | TransformRead]:
    """Create Transform

     Author a SQL or Python transform in a project.

    A Python transform must return a ``__lodge_row_sources`` column: for each output
    row, a JSON list of the input rows it was built from,
    ``[{"input": "<input name>", "row_id": "<that row's __row_id>"}]``. Without it no
    value built from the output can be traced to its source, and the response's
    ``warnings`` says so. SQL is traced for you.

    ``kind`` is ``sql`` or ``python``. ``inputs`` names each input table:
    ``[{"name": "machines", "kind": "datatable", "id": "<table id>"}]``; SQL reads
    an input by its ``name``. To run it in a pipeline, add a ``transform_run`` step
    whose config carries this transform's ``transform_id`` with
    ``update_pipeline_definition``. On a live pipeline a SQL transform reads only the
    rows its first input gained since the last window and appends its result.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (TransformCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TransformRead]
    """

    kwargs = _get_kwargs(
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: TransformCreate,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> HTTPValidationError | TransformRead | None:
    """Create Transform

     Author a SQL or Python transform in a project.

    A Python transform must return a ``__lodge_row_sources`` column: for each output
    row, a JSON list of the input rows it was built from,
    ``[{"input": "<input name>", "row_id": "<that row's __row_id>"}]``. Without it no
    value built from the output can be traced to its source, and the response's
    ``warnings`` says so. SQL is traced for you.

    ``kind`` is ``sql`` or ``python``. ``inputs`` names each input table:
    ``[{"name": "machines", "kind": "datatable", "id": "<table id>"}]``; SQL reads
    an input by its ``name``. To run it in a pipeline, add a ``transform_run`` step
    whose config carries this transform's ``transform_id`` with
    ``update_pipeline_definition``. On a live pipeline a SQL transform reads only the
    rows its first input gained since the last window and appends its result.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (TransformCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TransformRead
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            x_lodge_library_folder=x_lodge_library_folder,
        )
    ).parsed
