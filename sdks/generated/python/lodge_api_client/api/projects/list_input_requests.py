from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.input_request_read import InputRequestRead
from ...models.list_input_requests_status_type_0 import ListInputRequestsStatusType0
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    status: ListInputRequestsStatusType0 | None | Unset = UNSET,
    limit: int | Unset = 200,
    offset: int | Unset = 0,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_status: None | str | Unset
    if isinstance(status, Unset):
        json_status = UNSET
    elif isinstance(status, ListInputRequestsStatusType0):
        json_status = status.value
    else:
        json_status = status
    params["status"] = json_status

    params["limit"] = limit

    params["offset"] = offset

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/input-requests".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[InputRequestRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = InputRequestRead.from_dict(response_200_item_data)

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
) -> Response[HTTPValidationError | list[InputRequestRead]]:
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
    status: ListInputRequestsStatusType0 | None | Unset = UNSET,
    limit: int | Unset = 200,
    offset: int | Unset = 0,
) -> Response[HTTPValidationError | list[InputRequestRead]]:
    """List Input Requests

     The project's decision cards, newest first. Page with ``offset``: a
    page shorter than ``limit`` is the last one.

    Args:
        project_id (UUID):
        status (ListInputRequestsStatusType0 | None | Unset):
        limit (int | Unset):  Default: 200.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[InputRequestRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        status=status,
        limit=limit,
        offset=offset,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    status: ListInputRequestsStatusType0 | None | Unset = UNSET,
    limit: int | Unset = 200,
    offset: int | Unset = 0,
) -> HTTPValidationError | list[InputRequestRead] | None:
    """List Input Requests

     The project's decision cards, newest first. Page with ``offset``: a
    page shorter than ``limit`` is the last one.

    Args:
        project_id (UUID):
        status (ListInputRequestsStatusType0 | None | Unset):
        limit (int | Unset):  Default: 200.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[InputRequestRead]
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        status=status,
        limit=limit,
        offset=offset,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    status: ListInputRequestsStatusType0 | None | Unset = UNSET,
    limit: int | Unset = 200,
    offset: int | Unset = 0,
) -> Response[HTTPValidationError | list[InputRequestRead]]:
    """List Input Requests

     The project's decision cards, newest first. Page with ``offset``: a
    page shorter than ``limit`` is the last one.

    Args:
        project_id (UUID):
        status (ListInputRequestsStatusType0 | None | Unset):
        limit (int | Unset):  Default: 200.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[InputRequestRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        status=status,
        limit=limit,
        offset=offset,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    status: ListInputRequestsStatusType0 | None | Unset = UNSET,
    limit: int | Unset = 200,
    offset: int | Unset = 0,
) -> HTTPValidationError | list[InputRequestRead] | None:
    """List Input Requests

     The project's decision cards, newest first. Page with ``offset``: a
    page shorter than ``limit`` is the last one.

    Args:
        project_id (UUID):
        status (ListInputRequestsStatusType0 | None | Unset):
        limit (int | Unset):  Default: 200.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[InputRequestRead]
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            status=status,
            limit=limit,
            offset=offset,
        )
    ).parsed
