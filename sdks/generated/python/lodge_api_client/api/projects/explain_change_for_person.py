from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.explain_change_for_person_principal_kind import ExplainChangeForPersonPrincipalKind
from ...models.http_validation_error import HTTPValidationError
from ...models.person_spot_check import PersonSpotCheck
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    change_id: UUID,
    principal_kind: ExplainChangeForPersonPrincipalKind,
    principal_id: str,
    *,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["limit"] = limit

    params["offset"] = offset

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/admin/access/projects/{project_id}/change-sets/{change_id}/people/{principal_kind}/{principal_id}".format(
            project_id=quote(str(project_id), safe=""),
            change_id=quote(str(change_id), safe=""),
            principal_kind=quote(str(principal_kind), safe=""),
            principal_id=quote(str(principal_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | PersonSpotCheck | None:
    if response.status_code == 200:
        response_200 = PersonSpotCheck.from_dict(response.json())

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
) -> Response[HTTPValidationError | PersonSpotCheck]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    change_id: UUID,
    principal_kind: ExplainChangeForPersonPrincipalKind,
    principal_id: str,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> Response[HTTPValidationError | PersonSpotCheck]:
    """Explain Change For Person

     After this change, which records this person sees, with why. Changes come first.

    Args:
        project_id (UUID):
        change_id (UUID):
        principal_kind (ExplainChangeForPersonPrincipalKind):
        principal_id (str):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | PersonSpotCheck]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        change_id=change_id,
        principal_kind=principal_kind,
        principal_id=principal_id,
        limit=limit,
        offset=offset,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    change_id: UUID,
    principal_kind: ExplainChangeForPersonPrincipalKind,
    principal_id: str,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> HTTPValidationError | PersonSpotCheck | None:
    """Explain Change For Person

     After this change, which records this person sees, with why. Changes come first.

    Args:
        project_id (UUID):
        change_id (UUID):
        principal_kind (ExplainChangeForPersonPrincipalKind):
        principal_id (str):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | PersonSpotCheck
    """

    return sync_detailed(
        project_id=project_id,
        change_id=change_id,
        principal_kind=principal_kind,
        principal_id=principal_id,
        client=client,
        limit=limit,
        offset=offset,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    change_id: UUID,
    principal_kind: ExplainChangeForPersonPrincipalKind,
    principal_id: str,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> Response[HTTPValidationError | PersonSpotCheck]:
    """Explain Change For Person

     After this change, which records this person sees, with why. Changes come first.

    Args:
        project_id (UUID):
        change_id (UUID):
        principal_kind (ExplainChangeForPersonPrincipalKind):
        principal_id (str):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | PersonSpotCheck]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        change_id=change_id,
        principal_kind=principal_kind,
        principal_id=principal_id,
        limit=limit,
        offset=offset,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    change_id: UUID,
    principal_kind: ExplainChangeForPersonPrincipalKind,
    principal_id: str,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> HTTPValidationError | PersonSpotCheck | None:
    """Explain Change For Person

     After this change, which records this person sees, with why. Changes come first.

    Args:
        project_id (UUID):
        change_id (UUID):
        principal_kind (ExplainChangeForPersonPrincipalKind):
        principal_id (str):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | PersonSpotCheck
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            change_id=change_id,
            principal_kind=principal_kind,
            principal_id=principal_id,
            client=client,
            limit=limit,
            offset=offset,
        )
    ).parsed
