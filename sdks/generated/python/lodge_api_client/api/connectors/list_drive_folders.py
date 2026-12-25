from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.drive_folder_page import DriveFolderPage
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    connector_id: UUID,
    *,
    parent: str | Unset = "root",
    page_token: None | str | Unset = UNSET,
    drive_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["parent"] = parent

    json_page_token: None | str | Unset
    if isinstance(page_token, Unset):
        json_page_token = UNSET
    else:
        json_page_token = page_token
    params["page_token"] = json_page_token

    json_drive_id: None | str | Unset
    if isinstance(drive_id, Unset):
        json_drive_id = UNSET
    else:
        json_drive_id = drive_id
    params["drive_id"] = json_drive_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/connectors/{connector_id}/drive/folders".format(
            connector_id=quote(str(connector_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> DriveFolderPage | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = DriveFolderPage.from_dict(response.json())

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
) -> Response[DriveFolderPage | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    parent: str | Unset = "root",
    page_token: None | str | Unset = UNSET,
    drive_id: None | str | Unset = UNSET,
) -> Response[DriveFolderPage | HTTPValidationError]:
    """List Drive Folders

     List immediate subfolders for the folder picker modal.

    Args:
        connector_id (UUID):
        parent (str | Unset):  Default: 'root'.
        page_token (None | str | Unset):
        drive_id (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DriveFolderPage | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        connector_id=connector_id,
        parent=parent,
        page_token=page_token,
        drive_id=drive_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    parent: str | Unset = "root",
    page_token: None | str | Unset = UNSET,
    drive_id: None | str | Unset = UNSET,
) -> DriveFolderPage | HTTPValidationError | None:
    """List Drive Folders

     List immediate subfolders for the folder picker modal.

    Args:
        connector_id (UUID):
        parent (str | Unset):  Default: 'root'.
        page_token (None | str | Unset):
        drive_id (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DriveFolderPage | HTTPValidationError
    """

    return sync_detailed(
        connector_id=connector_id,
        client=client,
        parent=parent,
        page_token=page_token,
        drive_id=drive_id,
    ).parsed


async def asyncio_detailed(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    parent: str | Unset = "root",
    page_token: None | str | Unset = UNSET,
    drive_id: None | str | Unset = UNSET,
) -> Response[DriveFolderPage | HTTPValidationError]:
    """List Drive Folders

     List immediate subfolders for the folder picker modal.

    Args:
        connector_id (UUID):
        parent (str | Unset):  Default: 'root'.
        page_token (None | str | Unset):
        drive_id (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DriveFolderPage | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        connector_id=connector_id,
        parent=parent,
        page_token=page_token,
        drive_id=drive_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    connector_id: UUID,
    *,
    client: AuthenticatedClient,
    parent: str | Unset = "root",
    page_token: None | str | Unset = UNSET,
    drive_id: None | str | Unset = UNSET,
) -> DriveFolderPage | HTTPValidationError | None:
    """List Drive Folders

     List immediate subfolders for the folder picker modal.

    Args:
        connector_id (UUID):
        parent (str | Unset):  Default: 'root'.
        page_token (None | str | Unset):
        drive_id (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DriveFolderPage | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            connector_id=connector_id,
            client=client,
            parent=parent,
            page_token=page_token,
            drive_id=drive_id,
        )
    ).parsed
