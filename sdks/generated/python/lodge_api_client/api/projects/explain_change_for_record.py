from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.record_spot_check import RecordSpotCheck
from ...types import Response


def _get_kwargs(
    project_id: UUID,
    change_id: UUID,
    record_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/admin/access/projects/{project_id}/change-sets/{change_id}/records/{record_id}".format(
            project_id=quote(str(project_id), safe=""),
            change_id=quote(str(change_id), safe=""),
            record_id=quote(str(record_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | RecordSpotCheck | None:
    if response.status_code == 200:
        response_200 = RecordSpotCheck.from_dict(response.json())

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
) -> Response[HTTPValidationError | RecordSpotCheck]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    change_id: UUID,
    record_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | RecordSpotCheck]:
    """Explain Change For Record

     After this change, who sees this record, with why.

    Args:
        project_id (UUID):
        change_id (UUID):
        record_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | RecordSpotCheck]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        change_id=change_id,
        record_id=record_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    change_id: UUID,
    record_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | RecordSpotCheck | None:
    """Explain Change For Record

     After this change, who sees this record, with why.

    Args:
        project_id (UUID):
        change_id (UUID):
        record_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | RecordSpotCheck
    """

    return sync_detailed(
        project_id=project_id,
        change_id=change_id,
        record_id=record_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    change_id: UUID,
    record_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | RecordSpotCheck]:
    """Explain Change For Record

     After this change, who sees this record, with why.

    Args:
        project_id (UUID):
        change_id (UUID):
        record_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | RecordSpotCheck]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        change_id=change_id,
        record_id=record_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    change_id: UUID,
    record_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | RecordSpotCheck | None:
    """Explain Change For Record

     After this change, who sees this record, with why.

    Args:
        project_id (UUID):
        change_id (UUID):
        record_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | RecordSpotCheck
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            change_id=change_id,
            record_id=record_id,
            client=client,
        )
    ).parsed
