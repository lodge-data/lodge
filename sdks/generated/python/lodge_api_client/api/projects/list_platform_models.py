from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.platform_model_publication_read import PlatformModelPublicationRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_branch_id, Unset):
        headers["X-Lodge-Branch-Id"] = x_lodge_branch_id

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/model-publications".format(
            project_id=quote(str(project_id), safe=""),
        ),
    }

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[PlatformModelPublicationRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = PlatformModelPublicationRead.from_dict(response_200_item_data)

            response_200.append(response_200_item)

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
) -> Response[HTTPValidationError | list[PlatformModelPublicationRead]]:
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
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[PlatformModelPublicationRead]]:
    """List Platform Models

    Args:
        project_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[PlatformModelPublicationRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[PlatformModelPublicationRead] | None:
    """List Platform Models

    Args:
        project_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[PlatformModelPublicationRead]
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        x_lodge_branch_id=x_lodge_branch_id,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | list[PlatformModelPublicationRead]]:
    """List Platform Models

    Args:
        project_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[PlatformModelPublicationRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | list[PlatformModelPublicationRead] | None:
    """List Platform Models

    Args:
        project_id (UUID):
        x_lodge_branch_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[PlatformModelPublicationRead]
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            x_lodge_branch_id=x_lodge_branch_id,
        )
    ).parsed
