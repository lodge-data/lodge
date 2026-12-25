from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.app_template_update_preview import AppTemplateUpdatePreview
from ...models.app_template_update_request import AppTemplateUpdateRequest
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    project_id: UUID,
    install_id: UUID,
    *,
    body: AppTemplateUpdateRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/app-template-installs/{install_id}/update/preview".format(
            project_id=quote(str(project_id), safe=""),
            install_id=quote(str(install_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AppTemplateUpdatePreview | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = AppTemplateUpdatePreview.from_dict(response.json())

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
) -> Response[AppTemplateUpdatePreview | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    install_id: UUID,
    *,
    client: AuthenticatedClient,
    body: AppTemplateUpdateRequest,
) -> Response[AppTemplateUpdatePreview | HTTPValidationError]:
    """Preview App Template Update

     Everything an update would change, and every conflict to resolve. Writes nothing.

    Args:
        project_id (UUID):
        install_id (UUID):
        body (AppTemplateUpdateRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppTemplateUpdatePreview | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        install_id=install_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    install_id: UUID,
    *,
    client: AuthenticatedClient,
    body: AppTemplateUpdateRequest,
) -> AppTemplateUpdatePreview | HTTPValidationError | None:
    """Preview App Template Update

     Everything an update would change, and every conflict to resolve. Writes nothing.

    Args:
        project_id (UUID):
        install_id (UUID):
        body (AppTemplateUpdateRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppTemplateUpdatePreview | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        install_id=install_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    install_id: UUID,
    *,
    client: AuthenticatedClient,
    body: AppTemplateUpdateRequest,
) -> Response[AppTemplateUpdatePreview | HTTPValidationError]:
    """Preview App Template Update

     Everything an update would change, and every conflict to resolve. Writes nothing.

    Args:
        project_id (UUID):
        install_id (UUID):
        body (AppTemplateUpdateRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppTemplateUpdatePreview | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        install_id=install_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    install_id: UUID,
    *,
    client: AuthenticatedClient,
    body: AppTemplateUpdateRequest,
) -> AppTemplateUpdatePreview | HTTPValidationError | None:
    """Preview App Template Update

     Everything an update would change, and every conflict to resolve. Writes nothing.

    Args:
        project_id (UUID):
        install_id (UUID):
        body (AppTemplateUpdateRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppTemplateUpdatePreview | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            install_id=install_id,
            client=client,
            body=body,
        )
    ).parsed
