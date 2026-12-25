from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.app_template_install_result import AppTemplateInstallResult
from ...models.http_validation_error import HTTPValidationError
from ...models.install_bindings import InstallBindings
from ...types import Response


def _get_kwargs(
    project_id: UUID,
    template_id: UUID,
    *,
    body: InstallBindings,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/app-templates/{template_id}/install".format(
            project_id=quote(str(project_id), safe=""),
            template_id=quote(str(template_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AppTemplateInstallResult | HTTPValidationError | None:
    if response.status_code == 201:
        response_201 = AppTemplateInstallResult.from_dict(response.json())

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
) -> Response[AppTemplateInstallResult | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    template_id: UUID,
    *,
    client: AuthenticatedClient,
    body: InstallBindings,
) -> Response[AppTemplateInstallResult | HTTPValidationError]:
    """Install App Template

    Args:
        project_id (UUID):
        template_id (UUID):
        body (InstallBindings):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppTemplateInstallResult | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        template_id=template_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    template_id: UUID,
    *,
    client: AuthenticatedClient,
    body: InstallBindings,
) -> AppTemplateInstallResult | HTTPValidationError | None:
    """Install App Template

    Args:
        project_id (UUID):
        template_id (UUID):
        body (InstallBindings):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppTemplateInstallResult | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        template_id=template_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    template_id: UUID,
    *,
    client: AuthenticatedClient,
    body: InstallBindings,
) -> Response[AppTemplateInstallResult | HTTPValidationError]:
    """Install App Template

    Args:
        project_id (UUID):
        template_id (UUID):
        body (InstallBindings):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppTemplateInstallResult | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        template_id=template_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    template_id: UUID,
    *,
    client: AuthenticatedClient,
    body: InstallBindings,
) -> AppTemplateInstallResult | HTTPValidationError | None:
    """Install App Template

    Args:
        project_id (UUID):
        template_id (UUID):
        body (InstallBindings):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppTemplateInstallResult | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            template_id=template_id,
            client=client,
            body=body,
        )
    ).parsed
