from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.aggregation_options import AggregationOptions
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    table_id: UUID,
    *,
    identity_columns: list[str] | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_identity_columns: list[str] | Unset = UNSET
    if not isinstance(identity_columns, Unset):
        json_identity_columns = identity_columns

    params["identity_columns"] = json_identity_columns

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/tables/{table_id}/ontology/aggregation-options".format(
            table_id=quote(str(table_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AggregationOptions | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = AggregationOptions.from_dict(response.json())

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
) -> Response[AggregationOptions | HTTPValidationError]:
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
    identity_columns: list[str] | Unset = UNSET,
) -> Response[AggregationOptions | HTTPValidationError]:
    """Get Aggregation Options

     Predict the consequence of each aggregation mode for this
    DataTable so the operator can pick with concrete numbers.

    Args:
        table_id (UUID):
        identity_columns (list[str] | Unset): Identity columns from the proposal. Repeat the param
            to pass multiple. Required to compute the dedup modes' predicted entity counts.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AggregationOptions | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        identity_columns=identity_columns,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    identity_columns: list[str] | Unset = UNSET,
) -> AggregationOptions | HTTPValidationError | None:
    """Get Aggregation Options

     Predict the consequence of each aggregation mode for this
    DataTable so the operator can pick with concrete numbers.

    Args:
        table_id (UUID):
        identity_columns (list[str] | Unset): Identity columns from the proposal. Repeat the param
            to pass multiple. Required to compute the dedup modes' predicted entity counts.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AggregationOptions | HTTPValidationError
    """

    return sync_detailed(
        table_id=table_id,
        client=client,
        identity_columns=identity_columns,
    ).parsed


async def asyncio_detailed(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    identity_columns: list[str] | Unset = UNSET,
) -> Response[AggregationOptions | HTTPValidationError]:
    """Get Aggregation Options

     Predict the consequence of each aggregation mode for this
    DataTable so the operator can pick with concrete numbers.

    Args:
        table_id (UUID):
        identity_columns (list[str] | Unset): Identity columns from the proposal. Repeat the param
            to pass multiple. Required to compute the dedup modes' predicted entity counts.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AggregationOptions | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        table_id=table_id,
        identity_columns=identity_columns,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    table_id: UUID,
    *,
    client: AuthenticatedClient,
    identity_columns: list[str] | Unset = UNSET,
) -> AggregationOptions | HTTPValidationError | None:
    """Get Aggregation Options

     Predict the consequence of each aggregation mode for this
    DataTable so the operator can pick with concrete numbers.

    Args:
        table_id (UUID):
        identity_columns (list[str] | Unset): Identity columns from the proposal. Repeat the param
            to pass multiple. Required to compute the dedup modes' predicted entity counts.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AggregationOptions | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            table_id=table_id,
            client=client,
            identity_columns=identity_columns,
        )
    ).parsed
