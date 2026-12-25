from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.document_page_read import DocumentPageRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    document_id: UUID,
    page_number: int,
    *,
    project_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    elif isinstance(project_id, UUID):
        json_project_id = str(project_id)
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/documents/{document_id}/pages/{page_number}".format(
            document_id=quote(str(document_id), safe=""),
            page_number=quote(str(page_number), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> DocumentPageRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = DocumentPageRead.from_dict(response.json())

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
) -> Response[DocumentPageRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    document_id: UUID,
    page_number: int,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> Response[DocumentPageRead | HTTPValidationError]:
    """Get Document Page

     One page's text, assembled from its parsed elements in order and joined
    by a blank line, with each element's offsets in that text. ``project_id``,
    when given, must be the document's project.

    Args:
        document_id (UUID):
        page_number (int):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DocumentPageRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        document_id=document_id,
        page_number=page_number,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    document_id: UUID,
    page_number: int,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> DocumentPageRead | HTTPValidationError | None:
    """Get Document Page

     One page's text, assembled from its parsed elements in order and joined
    by a blank line, with each element's offsets in that text. ``project_id``,
    when given, must be the document's project.

    Args:
        document_id (UUID):
        page_number (int):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DocumentPageRead | HTTPValidationError
    """

    return sync_detailed(
        document_id=document_id,
        page_number=page_number,
        client=client,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    document_id: UUID,
    page_number: int,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> Response[DocumentPageRead | HTTPValidationError]:
    """Get Document Page

     One page's text, assembled from its parsed elements in order and joined
    by a blank line, with each element's offsets in that text. ``project_id``,
    when given, must be the document's project.

    Args:
        document_id (UUID):
        page_number (int):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[DocumentPageRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        document_id=document_id,
        page_number=page_number,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    document_id: UUID,
    page_number: int,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> DocumentPageRead | HTTPValidationError | None:
    """Get Document Page

     One page's text, assembled from its parsed elements in order and joined
    by a blank line, with each element's offsets in that text. ``project_id``,
    when given, must be the document's project.

    Args:
        document_id (UUID):
        page_number (int):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        DocumentPageRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            document_id=document_id,
            page_number=page_number,
            client=client,
            project_id=project_id,
        )
    ).parsed
