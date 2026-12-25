from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.public_app_evidence_documents_update import PublicAppEvidenceDocumentsUpdate
from ...models.public_app_publication_state import PublicAppPublicationState
from ...types import Response


def _get_kwargs(
    workspace_id: UUID,
    *,
    body: PublicAppEvidenceDocumentsUpdate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "put",
        "url": "/api/app-workspaces/{workspace_id}/publication/evidence-documents".format(
            workspace_id=quote(str(workspace_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | PublicAppPublicationState | None:
    if response.status_code == 200:
        response_200 = PublicAppPublicationState.from_dict(response.json())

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
) -> Response[HTTPValidationError | PublicAppPublicationState]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppEvidenceDocumentsUpdate,
) -> Response[HTTPValidationError | PublicAppPublicationState]:
    """Update Publication Evidence Documents

     Set the documents the published app releases to its viewers, without republishing.

    Each one needs ``asset.read.content`` on its project, which must be the app's
    project or a source project the app reads now. Its viewers then read its
    pages and the quotes cited from it, never its original file. Withdrawing one
    takes effect on the next request.

    Args:
        workspace_id (UUID):
        body (PublicAppEvidenceDocumentsUpdate): The complete list of evidence documents. A
            document left out is withdrawn.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | PublicAppPublicationState]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppEvidenceDocumentsUpdate,
) -> HTTPValidationError | PublicAppPublicationState | None:
    """Update Publication Evidence Documents

     Set the documents the published app releases to its viewers, without republishing.

    Each one needs ``asset.read.content`` on its project, which must be the app's
    project or a source project the app reads now. Its viewers then read its
    pages and the quotes cited from it, never its original file. Withdrawing one
    takes effect on the next request.

    Args:
        workspace_id (UUID):
        body (PublicAppEvidenceDocumentsUpdate): The complete list of evidence documents. A
            document left out is withdrawn.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | PublicAppPublicationState
    """

    return sync_detailed(
        workspace_id=workspace_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppEvidenceDocumentsUpdate,
) -> Response[HTTPValidationError | PublicAppPublicationState]:
    """Update Publication Evidence Documents

     Set the documents the published app releases to its viewers, without republishing.

    Each one needs ``asset.read.content`` on its project, which must be the app's
    project or a source project the app reads now. Its viewers then read its
    pages and the quotes cited from it, never its original file. Withdrawing one
    takes effect on the next request.

    Args:
        workspace_id (UUID):
        body (PublicAppEvidenceDocumentsUpdate): The complete list of evidence documents. A
            document left out is withdrawn.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | PublicAppPublicationState]
    """

    kwargs = _get_kwargs(
        workspace_id=workspace_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    workspace_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppEvidenceDocumentsUpdate,
) -> HTTPValidationError | PublicAppPublicationState | None:
    """Update Publication Evidence Documents

     Set the documents the published app releases to its viewers, without republishing.

    Each one needs ``asset.read.content`` on its project, which must be the app's
    project or a source project the app reads now. Its viewers then read its
    pages and the quotes cited from it, never its original file. Withdrawing one
    takes effect on the next request.

    Args:
        workspace_id (UUID):
        body (PublicAppEvidenceDocumentsUpdate): The complete list of evidence documents. A
            document left out is withdrawn.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | PublicAppPublicationState
    """

    return (
        await asyncio_detailed(
            workspace_id=workspace_id,
            client=client,
            body=body,
        )
    ).parsed
