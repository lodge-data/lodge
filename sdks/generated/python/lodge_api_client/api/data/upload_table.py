from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.table_upload_job_response import TableUploadJobResponse
from ...models.upload_table_body import UploadTableBody
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    body: UploadTableBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_library_folder, Unset):
        headers["X-Lodge-Library-Folder"] = x_lodge_library_folder

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/tables/upload",
    }

    _kwargs["files"] = body.to_multipart()

    headers["Content-Type"] = "multipart/form-data; boundary=+++"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TableUploadJobResponse | None:
    if response.status_code == 202:
        response_202 = TableUploadJobResponse.from_dict(response.json())

        return response_202

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[HTTPValidationError | TableUploadJobResponse]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: UploadTableBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[HTTPValidationError | TableUploadJobResponse]:
    """Upload Table

     Stage a CSV/Excel upload and enqueue async ingestion.

    Returns 202 with a job id; clients poll ``GET /jobs/{job_id}`` for
    status and read the materialized DataTable id from
    ``result_details.datatable_id`` when the job completes.

    Same-content idempotency: if the project already has a live
    DataTable with the same SHA-256 of the parsed source bytes, the
    response sets ``deduped=true`` + ``existing_table_id`` and skips
    the worker. Connector-driven re-syncs go through a different
    code path (the per-source dedup on
    ``(project_id, connector_config_id, source_path)``).

    ``append_to_table_id``: chunked-upload path for extracts larger
    than the per-file bound. The chunk's rows are appended to the
    existing DataTable (schema-compat enforced by the worker) instead
    of creating a new table. The project-level content-hash dedup is
    skipped — appends dedupe per-table on the chunk hash inside
    ``commit_append``, so re-sending an identical chunk is a no-op
    rather than a duplicate append.

    ``replace_table_id``: replaces every row of an existing uploaded
    DataTable with this file's rows as a new transaction, keeping the
    table's id, name, and history. The file must carry exactly the
    table's columns (the same check appends use). Only tables the server
    stamped as plain uploads qualify; any other producer's table is refused
    with 409. A table bound to a spreadsheet qualifies: that spreadsheet's
    next materialize is refused with 409 until it is synced from the new
    version, so it cannot overwrite the replaced rows. The caller needs
    ``asset.write.content`` on the table through its audience. The
    project-level content-hash dedup is skipped.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (UploadTableBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TableUploadJobResponse]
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
    body: UploadTableBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> HTTPValidationError | TableUploadJobResponse | None:
    """Upload Table

     Stage a CSV/Excel upload and enqueue async ingestion.

    Returns 202 with a job id; clients poll ``GET /jobs/{job_id}`` for
    status and read the materialized DataTable id from
    ``result_details.datatable_id`` when the job completes.

    Same-content idempotency: if the project already has a live
    DataTable with the same SHA-256 of the parsed source bytes, the
    response sets ``deduped=true`` + ``existing_table_id`` and skips
    the worker. Connector-driven re-syncs go through a different
    code path (the per-source dedup on
    ``(project_id, connector_config_id, source_path)``).

    ``append_to_table_id``: chunked-upload path for extracts larger
    than the per-file bound. The chunk's rows are appended to the
    existing DataTable (schema-compat enforced by the worker) instead
    of creating a new table. The project-level content-hash dedup is
    skipped — appends dedupe per-table on the chunk hash inside
    ``commit_append``, so re-sending an identical chunk is a no-op
    rather than a duplicate append.

    ``replace_table_id``: replaces every row of an existing uploaded
    DataTable with this file's rows as a new transaction, keeping the
    table's id, name, and history. The file must carry exactly the
    table's columns (the same check appends use). Only tables the server
    stamped as plain uploads qualify; any other producer's table is refused
    with 409. A table bound to a spreadsheet qualifies: that spreadsheet's
    next materialize is refused with 409 until it is synced from the new
    version, so it cannot overwrite the replaced rows. The caller needs
    ``asset.write.content`` on the table through its audience. The
    project-level content-hash dedup is skipped.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (UploadTableBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TableUploadJobResponse
    """

    return sync_detailed(
        client=client,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: UploadTableBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[HTTPValidationError | TableUploadJobResponse]:
    """Upload Table

     Stage a CSV/Excel upload and enqueue async ingestion.

    Returns 202 with a job id; clients poll ``GET /jobs/{job_id}`` for
    status and read the materialized DataTable id from
    ``result_details.datatable_id`` when the job completes.

    Same-content idempotency: if the project already has a live
    DataTable with the same SHA-256 of the parsed source bytes, the
    response sets ``deduped=true`` + ``existing_table_id`` and skips
    the worker. Connector-driven re-syncs go through a different
    code path (the per-source dedup on
    ``(project_id, connector_config_id, source_path)``).

    ``append_to_table_id``: chunked-upload path for extracts larger
    than the per-file bound. The chunk's rows are appended to the
    existing DataTable (schema-compat enforced by the worker) instead
    of creating a new table. The project-level content-hash dedup is
    skipped — appends dedupe per-table on the chunk hash inside
    ``commit_append``, so re-sending an identical chunk is a no-op
    rather than a duplicate append.

    ``replace_table_id``: replaces every row of an existing uploaded
    DataTable with this file's rows as a new transaction, keeping the
    table's id, name, and history. The file must carry exactly the
    table's columns (the same check appends use). Only tables the server
    stamped as plain uploads qualify; any other producer's table is refused
    with 409. A table bound to a spreadsheet qualifies: that spreadsheet's
    next materialize is refused with 409 until it is synced from the new
    version, so it cannot overwrite the replaced rows. The caller needs
    ``asset.write.content`` on the table through its audience. The
    project-level content-hash dedup is skipped.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (UploadTableBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TableUploadJobResponse]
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
    body: UploadTableBody,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> HTTPValidationError | TableUploadJobResponse | None:
    """Upload Table

     Stage a CSV/Excel upload and enqueue async ingestion.

    Returns 202 with a job id; clients poll ``GET /jobs/{job_id}`` for
    status and read the materialized DataTable id from
    ``result_details.datatable_id`` when the job completes.

    Same-content idempotency: if the project already has a live
    DataTable with the same SHA-256 of the parsed source bytes, the
    response sets ``deduped=true`` + ``existing_table_id`` and skips
    the worker. Connector-driven re-syncs go through a different
    code path (the per-source dedup on
    ``(project_id, connector_config_id, source_path)``).

    ``append_to_table_id``: chunked-upload path for extracts larger
    than the per-file bound. The chunk's rows are appended to the
    existing DataTable (schema-compat enforced by the worker) instead
    of creating a new table. The project-level content-hash dedup is
    skipped — appends dedupe per-table on the chunk hash inside
    ``commit_append``, so re-sending an identical chunk is a no-op
    rather than a duplicate append.

    ``replace_table_id``: replaces every row of an existing uploaded
    DataTable with this file's rows as a new transaction, keeping the
    table's id, name, and history. The file must carry exactly the
    table's columns (the same check appends use). Only tables the server
    stamped as plain uploads qualify; any other producer's table is refused
    with 409. A table bound to a spreadsheet qualifies: that spreadsheet's
    next materialize is refused with 409 until it is synced from the new
    version, so it cannot overwrite the replaced rows. The caller needs
    ``asset.write.content`` on the table through its audience. The
    project-level content-hash dedup is skipped.

    Args:
        x_lodge_library_folder (UUID | Unset):
        body (UploadTableBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TableUploadJobResponse
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            x_lodge_library_folder=x_lodge_library_folder,
        )
    ).parsed
