from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.app_template_install_list import AppTemplateInstallList
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    app_workspace_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_app_workspace_id: None | str | Unset
    if isinstance(app_workspace_id, Unset):
        json_app_workspace_id = UNSET
    elif isinstance(app_workspace_id, UUID):
        json_app_workspace_id = str(app_workspace_id)
    else:
        json_app_workspace_id = app_workspace_id
    params["app_workspace_id"] = json_app_workspace_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/app-template-installs".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AppTemplateInstallList | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = AppTemplateInstallList.from_dict(response.json())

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
) -> Response[AppTemplateInstallList | HTTPValidationError]:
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
    app_workspace_id: None | Unset | UUID = UNSET,
) -> Response[AppTemplateInstallList | HTTPValidationError]:
    """List App Template Installs

     Apps installed from templates in this project, with whether each has an update.

    Args:
        project_id (UUID):
        app_workspace_id (None | Unset | UUID): Only the install of this app, when it came from a
            template.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppTemplateInstallList | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        app_workspace_id=app_workspace_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    app_workspace_id: None | Unset | UUID = UNSET,
) -> AppTemplateInstallList | HTTPValidationError | None:
    """List App Template Installs

     Apps installed from templates in this project, with whether each has an update.

    Args:
        project_id (UUID):
        app_workspace_id (None | Unset | UUID): Only the install of this app, when it came from a
            template.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppTemplateInstallList | HTTPValidationError
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        app_workspace_id=app_workspace_id,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    app_workspace_id: None | Unset | UUID = UNSET,
) -> Response[AppTemplateInstallList | HTTPValidationError]:
    """List App Template Installs

     Apps installed from templates in this project, with whether each has an update.

    Args:
        project_id (UUID):
        app_workspace_id (None | Unset | UUID): Only the install of this app, when it came from a
            template.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AppTemplateInstallList | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        app_workspace_id=app_workspace_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    app_workspace_id: None | Unset | UUID = UNSET,
) -> AppTemplateInstallList | HTTPValidationError | None:
    """List App Template Installs

     Apps installed from templates in this project, with whether each has an update.

    Args:
        project_id (UUID):
        app_workspace_id (None | Unset | UUID): Only the install of this app, when it came from a
            template.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AppTemplateInstallList | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            app_workspace_id=app_workspace_id,
        )
    ).parsed
