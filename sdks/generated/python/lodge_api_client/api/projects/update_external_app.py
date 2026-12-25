from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.external_app_read import ExternalAppRead
from ...models.external_app_update import ExternalAppUpdate
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    project_id: UUID,
    external_app_id: UUID,
    *,
    body: ExternalAppUpdate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/projects/{project_id}/external-apps/{external_app_id}".format(
            project_id=quote(str(project_id), safe=""),
            external_app_id=quote(str(external_app_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> ExternalAppRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = ExternalAppRead.from_dict(response.json())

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
) -> Response[ExternalAppRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    external_app_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ExternalAppUpdate,
) -> Response[ExternalAppRead | HTTPValidationError]:
    """Update External App

     Rename the app, change the origins allowed to call Lodge as it, or change
    its source projects or evidence documents.

    Args:
        project_id (UUID):
        external_app_id (UUID):
        body (ExternalAppUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ExternalAppRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        external_app_id=external_app_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    external_app_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ExternalAppUpdate,
) -> ExternalAppRead | HTTPValidationError | None:
    """Update External App

     Rename the app, change the origins allowed to call Lodge as it, or change
    its source projects or evidence documents.

    Args:
        project_id (UUID):
        external_app_id (UUID):
        body (ExternalAppUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ExternalAppRead | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        external_app_id=external_app_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    external_app_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ExternalAppUpdate,
) -> Response[ExternalAppRead | HTTPValidationError]:
    """Update External App

     Rename the app, change the origins allowed to call Lodge as it, or change
    its source projects or evidence documents.

    Args:
        project_id (UUID):
        external_app_id (UUID):
        body (ExternalAppUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[ExternalAppRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        external_app_id=external_app_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    external_app_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ExternalAppUpdate,
) -> ExternalAppRead | HTTPValidationError | None:
    """Update External App

     Rename the app, change the origins allowed to call Lodge as it, or change
    its source projects or evidence documents.

    Args:
        project_id (UUID):
        external_app_id (UUID):
        body (ExternalAppUpdate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        ExternalAppRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            external_app_id=external_app_id,
            client=client,
            body=body,
        )
    ).parsed
