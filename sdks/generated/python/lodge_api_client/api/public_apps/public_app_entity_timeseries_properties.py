from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.time_series_property_summary import TimeSeriesPropertySummary
from ...types import UNSET, Response, Unset


def _get_kwargs(
    token: str,
    entity_id: UUID,
    *,
    project_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}/ontology/entities/{entity_id}/timeseries".format(
            token=quote(str(token), safe=""),
            entity_id=quote(str(entity_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | HTTPValidationError | list[TimeSeriesPropertySummary] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = TimeSeriesPropertySummary.from_dict(response_200_item_data)

            response_200.append(response_200_item)

        return response_200

    if response.status_code == 401:
        response_401 = cast(Any, None)
        return response_401

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[Any | HTTPValidationError | list[TimeSeriesPropertySummary]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | HTTPValidationError | list[TimeSeriesPropertySummary]]:
    """Public App Entity Timeseries Properties

     Which properties on this entity are timelines.

    Reading a series requires knowing its name, so without this the UI had
    no way to discover that an entity HAS timelines at all.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError | list[TimeSeriesPropertySummary]]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_id=entity_id,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    project_id: None | str | Unset = UNSET,
) -> Any | HTTPValidationError | list[TimeSeriesPropertySummary] | None:
    """Public App Entity Timeseries Properties

     Which properties on this entity are timelines.

    Reading a series requires knowing its name, so without this the UI had
    no way to discover that an entity HAS timelines at all.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError | list[TimeSeriesPropertySummary]
    """

    return sync_detailed(
        token=token,
        entity_id=entity_id,
        client=client,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | HTTPValidationError | list[TimeSeriesPropertySummary]]:
    """Public App Entity Timeseries Properties

     Which properties on this entity are timelines.

    Reading a series requires knowing its name, so without this the UI had
    no way to discover that an entity HAS timelines at all.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError | list[TimeSeriesPropertySummary]]
    """

    kwargs = _get_kwargs(
        token=token,
        entity_id=entity_id,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    entity_id: UUID,
    *,
    client: AuthenticatedClient | Client,
    project_id: None | str | Unset = UNSET,
) -> Any | HTTPValidationError | list[TimeSeriesPropertySummary] | None:
    """Public App Entity Timeseries Properties

     Which properties on this entity are timelines.

    Reading a series requires knowing its name, so without this the UI had
    no way to discover that an entity HAS timelines at all.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        entity_id (UUID):
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError | list[TimeSeriesPropertySummary]
    """

    return (
        await asyncio_detailed(
            token=token,
            entity_id=entity_id,
            client=client,
            project_id=project_id,
        )
    ).parsed
