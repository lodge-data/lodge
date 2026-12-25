from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.quote_verification_read import QuoteVerificationRead
from ...models.verify_quote_request import VerifyQuoteRequest
from ...types import UNSET, Response, Unset


def _get_kwargs(
    document_id: UUID,
    *,
    body: VerifyQuoteRequest,
    project_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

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
        "method": "post",
        "url": "/api/documents/{document_id}/verify-quote".format(
            document_id=quote(str(document_id), safe=""),
        ),
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | QuoteVerificationRead | None:
    if response.status_code == 200:
        response_200 = QuoteVerificationRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | QuoteVerificationRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    document_id: UUID,
    *,
    client: AuthenticatedClient,
    body: VerifyQuoteRequest,
    project_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | QuoteVerificationRead]:
    """Verify Quote

     Check that ``quote`` appears verbatim (normalised) on the cited page or
    chunk. A mismatch is a 200 with ``status`` set, not an error.

    Args:
        document_id (UUID):
        project_id (None | Unset | UUID):
        body (VerifyQuoteRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | QuoteVerificationRead]
    """

    kwargs = _get_kwargs(
        document_id=document_id,
        body=body,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    document_id: UUID,
    *,
    client: AuthenticatedClient,
    body: VerifyQuoteRequest,
    project_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | QuoteVerificationRead | None:
    """Verify Quote

     Check that ``quote`` appears verbatim (normalised) on the cited page or
    chunk. A mismatch is a 200 with ``status`` set, not an error.

    Args:
        document_id (UUID):
        project_id (None | Unset | UUID):
        body (VerifyQuoteRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | QuoteVerificationRead
    """

    return sync_detailed(
        document_id=document_id,
        client=client,
        body=body,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    document_id: UUID,
    *,
    client: AuthenticatedClient,
    body: VerifyQuoteRequest,
    project_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | QuoteVerificationRead]:
    """Verify Quote

     Check that ``quote`` appears verbatim (normalised) on the cited page or
    chunk. A mismatch is a 200 with ``status`` set, not an error.

    Args:
        document_id (UUID):
        project_id (None | Unset | UUID):
        body (VerifyQuoteRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | QuoteVerificationRead]
    """

    kwargs = _get_kwargs(
        document_id=document_id,
        body=body,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    document_id: UUID,
    *,
    client: AuthenticatedClient,
    body: VerifyQuoteRequest,
    project_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | QuoteVerificationRead | None:
    """Verify Quote

     Check that ``quote`` appears verbatim (normalised) on the cited page or
    chunk. A mismatch is a 200 with ``status`` set, not an error.

    Args:
        document_id (UUID):
        project_id (None | Unset | UUID):
        body (VerifyQuoteRequest):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | QuoteVerificationRead
    """

    return (
        await asyncio_detailed(
            document_id=document_id,
            client=client,
            body=body,
            project_id=project_id,
        )
    ).parsed
