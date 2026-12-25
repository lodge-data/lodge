from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.property_value_page import PropertyValuePage
from ...types import UNSET, Response, Unset


def _get_kwargs(
    token: str,
    *,
    key: str,
    q: None | str | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    project_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["key"] = key

    json_q: None | str | Unset
    if isinstance(q, Unset):
        json_q = UNSET
    else:
        json_q = q
    params["q"] = json_q

    params["limit"] = limit

    params["offset"] = offset

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}/ontology/entities/property-values".format(
            token=quote(str(token), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | HTTPValidationError | PropertyValuePage | None:
    if response.status_code == 200:
        response_200 = PropertyValuePage.from_dict(response.json())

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
) -> Response[Any | HTTPValidationError | PropertyValuePage]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    key: str,
    q: None | str | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | HTTPValidationError | PropertyValuePage]:
    """Public App Entity Property Values

     The complete, searchable value vocabulary for one property.

    Facets deliberately truncate to a top-values sample; a filter control
    needs the whole vocabulary. Values are revision-folded and access-gated
    exactly like the facet aggregates, paged with a window-function total
    so paging costs one query per page.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        key (str):
        q (None | str | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError | PropertyValuePage]
    """

    kwargs = _get_kwargs(
        token=token,
        key=key,
        q=q,
        limit=limit,
        offset=offset,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    key: str,
    q: None | str | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    project_id: None | str | Unset = UNSET,
) -> Any | HTTPValidationError | PropertyValuePage | None:
    """Public App Entity Property Values

     The complete, searchable value vocabulary for one property.

    Facets deliberately truncate to a top-values sample; a filter control
    needs the whole vocabulary. Values are revision-folded and access-gated
    exactly like the facet aggregates, paged with a window-function total
    so paging costs one query per page.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        key (str):
        q (None | str | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError | PropertyValuePage
    """

    return sync_detailed(
        token=token,
        client=client,
        key=key,
        q=q,
        limit=limit,
        offset=offset,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    key: str,
    q: None | str | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | HTTPValidationError | PropertyValuePage]:
    """Public App Entity Property Values

     The complete, searchable value vocabulary for one property.

    Facets deliberately truncate to a top-values sample; a filter control
    needs the whole vocabulary. Values are revision-folded and access-gated
    exactly like the facet aggregates, paged with a window-function total
    so paging costs one query per page.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        key (str):
        q (None | str | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError | PropertyValuePage]
    """

    kwargs = _get_kwargs(
        token=token,
        key=key,
        q=q,
        limit=limit,
        offset=offset,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    key: str,
    q: None | str | Unset = UNSET,
    limit: int | Unset = 50,
    offset: int | Unset = 0,
    project_id: None | str | Unset = UNSET,
) -> Any | HTTPValidationError | PropertyValuePage | None:
    """Public App Entity Property Values

     The complete, searchable value vocabulary for one property.

    Facets deliberately truncate to a top-values sample; a filter control
    needs the whole vocabulary. Values are revision-folded and access-gated
    exactly like the facet aggregates, paged with a window-function total
    so paging costs one query per page.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        key (str):
        q (None | str | Unset):
        limit (int | Unset):  Default: 50.
        offset (int | Unset):  Default: 0.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError | PropertyValuePage
    """

    return (
        await asyncio_detailed(
            token=token,
            client=client,
            key=key,
            q=q,
            limit=limit,
            offset=offset,
            project_id=project_id,
        )
    ).parsed
