from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.ambiguous_link_retraction_body import AmbiguousLinkRetractionBody
from ...models.ambiguous_link_retraction_read import AmbiguousLinkRetractionRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    body: AmbiguousLinkRetractionBody,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_branch_id, Unset):
        headers["X-Lodge-Branch-Id"] = x_lodge_branch_id

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/admin/entity-resolution-decisions/retract-ambiguous-links",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AmbiguousLinkRetractionRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = AmbiguousLinkRetractionRead.from_dict(response.json())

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
) -> Response[AmbiguousLinkRetractionRead | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: AmbiguousLinkRetractionBody,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[AmbiguousLinkRetractionRead | HTTPValidationError]:
    """Retract Ambiguous Cross Project Links

     Remove links a cross-project run applied to a source that names several targets.

    Selects every link of the type that a run applied itself (never one a
    person accepted or added) whose source record holds, or is proposed for,
    another target of that type. On a dry run (the default) nothing changes.
    Otherwise each link is deleted in the selected branch scope (X-Lodge-Branch-Id)
    and its decision reopened as a proposed review decision naming the
    competing targets, so later runs leave the pair for a person.

    Args:
        x_lodge_branch_id (None | Unset | UUID):
        body (AmbiguousLinkRetractionBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AmbiguousLinkRetractionRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: AmbiguousLinkRetractionBody,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> AmbiguousLinkRetractionRead | HTTPValidationError | None:
    """Retract Ambiguous Cross Project Links

     Remove links a cross-project run applied to a source that names several targets.

    Selects every link of the type that a run applied itself (never one a
    person accepted or added) whose source record holds, or is proposed for,
    another target of that type. On a dry run (the default) nothing changes.
    Otherwise each link is deleted in the selected branch scope (X-Lodge-Branch-Id)
    and its decision reopened as a proposed review decision naming the
    competing targets, so later runs leave the pair for a person.

    Args:
        x_lodge_branch_id (None | Unset | UUID):
        body (AmbiguousLinkRetractionBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AmbiguousLinkRetractionRead | HTTPValidationError
    """

    return sync_detailed(
        client=client,
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: AmbiguousLinkRetractionBody,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> Response[AmbiguousLinkRetractionRead | HTTPValidationError]:
    """Retract Ambiguous Cross Project Links

     Remove links a cross-project run applied to a source that names several targets.

    Selects every link of the type that a run applied itself (never one a
    person accepted or added) whose source record holds, or is proposed for,
    another target of that type. On a dry run (the default) nothing changes.
    Otherwise each link is deleted in the selected branch scope (X-Lodge-Branch-Id)
    and its decision reopened as a proposed review decision naming the
    competing targets, so later runs leave the pair for a person.

    Args:
        x_lodge_branch_id (None | Unset | UUID):
        body (AmbiguousLinkRetractionBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AmbiguousLinkRetractionRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        body=body,
        x_lodge_branch_id=x_lodge_branch_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: AmbiguousLinkRetractionBody,
    x_lodge_branch_id: None | Unset | UUID = UNSET,
) -> AmbiguousLinkRetractionRead | HTTPValidationError | None:
    """Retract Ambiguous Cross Project Links

     Remove links a cross-project run applied to a source that names several targets.

    Selects every link of the type that a run applied itself (never one a
    person accepted or added) whose source record holds, or is proposed for,
    another target of that type. On a dry run (the default) nothing changes.
    Otherwise each link is deleted in the selected branch scope (X-Lodge-Branch-Id)
    and its decision reopened as a proposed review decision naming the
    competing targets, so later runs leave the pair for a person.

    Args:
        x_lodge_branch_id (None | Unset | UUID):
        body (AmbiguousLinkRetractionBody):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AmbiguousLinkRetractionRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            x_lodge_branch_id=x_lodge_branch_id,
        )
    ).parsed
