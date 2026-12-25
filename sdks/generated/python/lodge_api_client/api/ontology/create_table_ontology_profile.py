from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.tabular_ontology_profile_read import TabularOntologyProfileRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    table_id: UUID,
    *,
    sample_limit: int | Unset = 20,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["sample_limit"] = sample_limit

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/tables/{table_id}/ontology/profile".format(
            table_id=quote(str(table_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TabularOntologyProfileRead | None:
    if response.status_code == 201:
        response_201 = TabularOntologyProfileRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | TabularOntologyProfileRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    sample_limit: int | Unset = 20,
) -> Response[HTTPValidationError | TabularOntologyProfileRead]:
    """Create Table Ontology Profile

    Args:
        table_id (UUID):
        sample_limit (int | Unset):  Default: 20.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TabularOntologyProfileRead]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        sample_limit=sample_limit,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    sample_limit: int | Unset = 20,
) -> HTTPValidationError | TabularOntologyProfileRead | None:
    """Create Table Ontology Profile

    Args:
        table_id (UUID):
        sample_limit (int | Unset):  Default: 20.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TabularOntologyProfileRead
    """

    return sync_detailed(
        table_id=table_id,
        client=client,
        sample_limit=sample_limit,
    ).parsed


async def asyncio_detailed(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    sample_limit: int | Unset = 20,
) -> Response[HTTPValidationError | TabularOntologyProfileRead]:
    """Create Table Ontology Profile

    Args:
        table_id (UUID):
        sample_limit (int | Unset):  Default: 20.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TabularOntologyProfileRead]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        sample_limit=sample_limit,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    sample_limit: int | Unset = 20,
) -> HTTPValidationError | TabularOntologyProfileRead | None:
    """Create Table Ontology Profile

    Args:
        table_id (UUID):
        sample_limit (int | Unset):  Default: 20.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TabularOntologyProfileRead
    """

    return (
        await asyncio_detailed(
            table_id=table_id,
            client=client,
            sample_limit=sample_limit,
        )
    ).parsed
