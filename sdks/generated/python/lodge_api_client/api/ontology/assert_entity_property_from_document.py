from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.entity_property_document_evidence import EntityPropertyDocumentEvidence
from ...models.entity_property_evidence_recorded import EntityPropertyEvidenceRecorded
from ...models.http_validation_error import HTTPValidationError
from ...types import Response


def _get_kwargs(
    entity_id: UUID,
    property_name: str,
    *,
    body: EntityPropertyDocumentEvidence,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/ontology/entities/{entity_id}/properties/{property_name}/document-evidence".format(
            entity_id=quote(str(entity_id), safe=""),
            property_name=quote(str(property_name), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EntityPropertyEvidenceRecorded | HTTPValidationError | None:
    if response.status_code == 201:
        response_201 = EntityPropertyEvidenceRecorded.from_dict(response.json())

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
) -> Response[EntityPropertyEvidenceRecorded | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: EntityPropertyDocumentEvidence,
) -> Response[EntityPropertyEvidenceRecorded | HTTPValidationError]:
    """Assert Entity Property From Document

     Write a property value with the document page and exact quote that state it.

    Use this when a value comes from a document: a limit in a permit, a figure in
    a report, a condition in an approval. The quote must appear on the cited page
    of the document (whitespace, quote marks, dashes and line-break hyphens are
    normalised; words, digits and case must match). A quote that is not on the
    page is refused with 422 and nothing is written; the response names the
    pages where it does occur, if any. Check a quote first with
    verify_document_quote when unsure.

    The value is written exactly as update_entity_profile writes it: the same
    permissions, type checks and the rule that a value which changed over time is
    written dated (`{"value": ..., "valid_from": ...}`), not flat. Set `corrects`
    when the new value fixes a mistake. The property's provenance then names the
    document, page, chunk and quote, which get_entity_property_provenance and the
    entity's citations return. The caller must be able to read the document's
    content. A document or entity the caller may not read answers 404.

    Args:
        entity_id (UUID):
        property_name (str):
        body (EntityPropertyDocumentEvidence):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityPropertyEvidenceRecorded | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        property_name=property_name,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: EntityPropertyDocumentEvidence,
) -> EntityPropertyEvidenceRecorded | HTTPValidationError | None:
    """Assert Entity Property From Document

     Write a property value with the document page and exact quote that state it.

    Use this when a value comes from a document: a limit in a permit, a figure in
    a report, a condition in an approval. The quote must appear on the cited page
    of the document (whitespace, quote marks, dashes and line-break hyphens are
    normalised; words, digits and case must match). A quote that is not on the
    page is refused with 422 and nothing is written; the response names the
    pages where it does occur, if any. Check a quote first with
    verify_document_quote when unsure.

    The value is written exactly as update_entity_profile writes it: the same
    permissions, type checks and the rule that a value which changed over time is
    written dated (`{"value": ..., "valid_from": ...}`), not flat. Set `corrects`
    when the new value fixes a mistake. The property's provenance then names the
    document, page, chunk and quote, which get_entity_property_provenance and the
    entity's citations return. The caller must be able to read the document's
    content. A document or entity the caller may not read answers 404.

    Args:
        entity_id (UUID):
        property_name (str):
        body (EntityPropertyDocumentEvidence):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityPropertyEvidenceRecorded | HTTPValidationError
    """

    return sync_detailed(
        entity_id=entity_id,
        property_name=property_name,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: EntityPropertyDocumentEvidence,
) -> Response[EntityPropertyEvidenceRecorded | HTTPValidationError]:
    """Assert Entity Property From Document

     Write a property value with the document page and exact quote that state it.

    Use this when a value comes from a document: a limit in a permit, a figure in
    a report, a condition in an approval. The quote must appear on the cited page
    of the document (whitespace, quote marks, dashes and line-break hyphens are
    normalised; words, digits and case must match). A quote that is not on the
    page is refused with 422 and nothing is written; the response names the
    pages where it does occur, if any. Check a quote first with
    verify_document_quote when unsure.

    The value is written exactly as update_entity_profile writes it: the same
    permissions, type checks and the rule that a value which changed over time is
    written dated (`{"value": ..., "valid_from": ...}`), not flat. Set `corrects`
    when the new value fixes a mistake. The property's provenance then names the
    document, page, chunk and quote, which get_entity_property_provenance and the
    entity's citations return. The caller must be able to read the document's
    content. A document or entity the caller may not read answers 404.

    Args:
        entity_id (UUID):
        property_name (str):
        body (EntityPropertyDocumentEvidence):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EntityPropertyEvidenceRecorded | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        entity_id=entity_id,
        property_name=property_name,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    entity_id: UUID,
    property_name: str,
    *,
    client: AuthenticatedClient,
    body: EntityPropertyDocumentEvidence,
) -> EntityPropertyEvidenceRecorded | HTTPValidationError | None:
    """Assert Entity Property From Document

     Write a property value with the document page and exact quote that state it.

    Use this when a value comes from a document: a limit in a permit, a figure in
    a report, a condition in an approval. The quote must appear on the cited page
    of the document (whitespace, quote marks, dashes and line-break hyphens are
    normalised; words, digits and case must match). A quote that is not on the
    page is refused with 422 and nothing is written; the response names the
    pages where it does occur, if any. Check a quote first with
    verify_document_quote when unsure.

    The value is written exactly as update_entity_profile writes it: the same
    permissions, type checks and the rule that a value which changed over time is
    written dated (`{"value": ..., "valid_from": ...}`), not flat. Set `corrects`
    when the new value fixes a mistake. The property's provenance then names the
    document, page, chunk and quote, which get_entity_property_provenance and the
    entity's citations return. The caller must be able to read the document's
    content. A document or entity the caller may not read answers 404.

    Args:
        entity_id (UUID):
        property_name (str):
        body (EntityPropertyDocumentEvidence):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EntityPropertyEvidenceRecorded | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            entity_id=entity_id,
            property_name=property_name,
            client=client,
            body=body,
        )
    ).parsed
