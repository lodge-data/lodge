from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.app_workspace_update import AppWorkspaceUpdate
from ...models.app_workspace_update_result import AppWorkspaceUpdateResult
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    workspace_id: UUID,
    *,
    body: AppWorkspaceUpdate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/app-workspaces/{workspace_id}".format(
            workspace_id=quote(str(workspace_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AppWorkspaceUpdateResult | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = AppWorkspaceUpdateResult.from_dict(response.json())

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
) -> Response[AppWorkspaceUpdateResult | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: AppWorkspaceUpdate,
) -> Response[AppWorkspaceUpdateResult | HTTPValidationError]:
    """Edit an app workspace's files by sending only the changes

     Edit app source by sending only what changes, never the whole app.

    Send `expected_revision` with `patch` (a standard unified diff, or the
    apply_patch envelope), `files_upsert` (whole contents of only the files you
    create or rewrite), `directories_upsert` and `delete_paths`; each request
    field documents its contract. The update is atomic: 409 names the current
    revision, and 422 describes a refused change, including invalid script syntax.

    Args:
        workspace_id (UUID):
        body (AppWorkspaceUpdate): Change an app workspace by sending only what changes.

            ``patch`` (a standard unified diff, or the apply_patch envelope) edits
            existing files, ``files_upsert`` creates or rewrites whole files,
            ``directories_upsert`` adds empty directories and ``delete_paths`` removes
            files or directories. They apply in the order deletes, upserts, patch
            against the current tree, so every file you do not name stays
            byte-for-byte. Never resend unchanged files. The update is atomic and
            guarded by ``expected_revision``: 409 names the current revision when it is
            stale, and 422 writes nothing when a patch or path is bad.

            ``source_files`` on its own is another spelling of ``files_upsert``. Only
            with ``replace_source_files: true`` is it a whole-tree replacement, for the
            rare deliberate rewrite; that mode cannot be combined with the changed-files
            fields.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppWorkspaceUpdateResult | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: AppWorkspaceUpdate,
) -> AppWorkspaceUpdateResult | HTTPValidationError | None:
    """Edit an app workspace's files by sending only the changes

     Edit app source by sending only what changes, never the whole app.

    Send `expected_revision` with `patch` (a standard unified diff, or the
    apply_patch envelope), `files_upsert` (whole contents of only the files you
    create or rewrite), `directories_upsert` and `delete_paths`; each request
    field documents its contract. The update is atomic: 409 names the current
    revision, and 422 describes a refused change, including invalid script syntax.

    Args:
        workspace_id (UUID):
        body (AppWorkspaceUpdate): Change an app workspace by sending only what changes.

            ``patch`` (a standard unified diff, or the apply_patch envelope) edits
            existing files, ``files_upsert`` creates or rewrites whole files,
            ``directories_upsert`` adds empty directories and ``delete_paths`` removes
            files or directories. They apply in the order deletes, upserts, patch
            against the current tree, so every file you do not name stays
            byte-for-byte. Never resend unchanged files. The update is atomic and
            guarded by ``expected_revision``: 409 names the current revision when it is
            stale, and 422 writes nothing when a patch or path is bad.

            ``source_files`` on its own is another spelling of ``files_upsert``. Only
            with ``replace_source_files: true`` is it a whole-tree replacement, for the
            rare deliberate rewrite; that mode cannot be combined with the changed-files
            fields.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppWorkspaceUpdateResult | HTTPValidationError
    """

    return sync_detailed(
        workspace_id=workspace_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: AppWorkspaceUpdate,
) -> Response[AppWorkspaceUpdateResult | HTTPValidationError]:
    """Edit an app workspace's files by sending only the changes

     Edit app source by sending only what changes, never the whole app.

    Send `expected_revision` with `patch` (a standard unified diff, or the
    apply_patch envelope), `files_upsert` (whole contents of only the files you
    create or rewrite), `directories_upsert` and `delete_paths`; each request
    field documents its contract. The update is atomic: 409 names the current
    revision, and 422 describes a refused change, including invalid script syntax.

    Args:
        workspace_id (UUID):
        body (AppWorkspaceUpdate): Change an app workspace by sending only what changes.

            ``patch`` (a standard unified diff, or the apply_patch envelope) edits
            existing files, ``files_upsert`` creates or rewrites whole files,
            ``directories_upsert`` adds empty directories and ``delete_paths`` removes
            files or directories. They apply in the order deletes, upserts, patch
            against the current tree, so every file you do not name stays
            byte-for-byte. Never resend unchanged files. The update is atomic and
            guarded by ``expected_revision``: 409 names the current revision when it is
            stale, and 422 writes nothing when a patch or path is bad.

            ``source_files`` on its own is another spelling of ``files_upsert``. Only
            with ``replace_source_files: true`` is it a whole-tree replacement, for the
            rare deliberate rewrite; that mode cannot be combined with the changed-files
            fields.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppWorkspaceUpdateResult | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: AppWorkspaceUpdate,
) -> AppWorkspaceUpdateResult | HTTPValidationError | None:
    """Edit an app workspace's files by sending only the changes

     Edit app source by sending only what changes, never the whole app.

    Send `expected_revision` with `patch` (a standard unified diff, or the
    apply_patch envelope), `files_upsert` (whole contents of only the files you
    create or rewrite), `directories_upsert` and `delete_paths`; each request
    field documents its contract. The update is atomic: 409 names the current
    revision, and 422 describes a refused change, including invalid script syntax.

    Args:
        workspace_id (UUID):
        body (AppWorkspaceUpdate): Change an app workspace by sending only what changes.

            ``patch`` (a standard unified diff, or the apply_patch envelope) edits
            existing files, ``files_upsert`` creates or rewrites whole files,
            ``directories_upsert`` adds empty directories and ``delete_paths`` removes
            files or directories. They apply in the order deletes, upserts, patch
            against the current tree, so every file you do not name stays
            byte-for-byte. Never resend unchanged files. The update is atomic and
            guarded by ``expected_revision``: 409 names the current revision when it is
            stale, and 422 writes nothing when a patch or path is bad.

            ``source_files`` on its own is another spelling of ``files_upsert``. Only
            with ``replace_source_files: true`` is it a whole-tree replacement, for the
            rare deliberate rewrite; that mode cannot be combined with the changed-files
            fields.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppWorkspaceUpdateResult | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            workspace_id=workspace_id,
            client=client,
            body=body,
        )
    ).parsed
