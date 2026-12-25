from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.identifier_resolve_response import IdentifierResolveResponse
from ...types import UNSET, Response, Unset


def _get_kwargs(
    token: str,
    *,
    q: str,
    project_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["q"] = q

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}/ontology/identifiers/resolve".format(
            token=quote(str(token), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | HTTPValidationError | IdentifierResolveResponse | None:
    if response.status_code == 200:
        response_200 = IdentifierResolveResponse.from_dict(response.json())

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
) -> Response[Any | HTTPValidationError | IdentifierResolveResponse]:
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
    q: str,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | HTTPValidationError | IdentifierResolveResponse]:
    """Public App Resolve Identifiers

     Find the entities that answer to source identifiers, following merges.

    When identity resolution merges entities, the survivor keeps one value per
    identifier property, but records elsewhere may still name a merged member
    by its old identifier. This reads the identifier claims (every identifier
    each entity ever carried, revoked claims excluded) and follows the active
    revision's merges on the caller's branch to the entity that is live now.

    Answers come from identifier claims only; a property value that was never
    recorded as a claim in the namespace does not resolve. Every submitted
    value is returned. An identifier that names several live entities is
    `ambiguous` and reports all of them. Entities the caller cannot read are
    omitted, so a hidden entity cannot be probed for: its identifier is reported
    `unresolved` like any other without a match.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        q (str): The JSON request body of the equivalent POST, base64url-encoded without padding.
            Encode the body canonically (sorted keys, no whitespace) so equal reads share one cache
            entry.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError | IdentifierResolveResponse]
    """

    kwargs = _get_kwargs(
        token=token,
        q=q,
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
    q: str,
    project_id: None | str | Unset = UNSET,
) -> Any | HTTPValidationError | IdentifierResolveResponse | None:
    """Public App Resolve Identifiers

     Find the entities that answer to source identifiers, following merges.

    When identity resolution merges entities, the survivor keeps one value per
    identifier property, but records elsewhere may still name a merged member
    by its old identifier. This reads the identifier claims (every identifier
    each entity ever carried, revoked claims excluded) and follows the active
    revision's merges on the caller's branch to the entity that is live now.

    Answers come from identifier claims only; a property value that was never
    recorded as a claim in the namespace does not resolve. Every submitted
    value is returned. An identifier that names several live entities is
    `ambiguous` and reports all of them. Entities the caller cannot read are
    omitted, so a hidden entity cannot be probed for: its identifier is reported
    `unresolved` like any other without a match.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        q (str): The JSON request body of the equivalent POST, base64url-encoded without padding.
            Encode the body canonically (sorted keys, no whitespace) so equal reads share one cache
            entry.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError | IdentifierResolveResponse
    """

    return sync_detailed(
        token=token,
        client=client,
        q=q,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    q: str,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | HTTPValidationError | IdentifierResolveResponse]:
    """Public App Resolve Identifiers

     Find the entities that answer to source identifiers, following merges.

    When identity resolution merges entities, the survivor keeps one value per
    identifier property, but records elsewhere may still name a merged member
    by its old identifier. This reads the identifier claims (every identifier
    each entity ever carried, revoked claims excluded) and follows the active
    revision's merges on the caller's branch to the entity that is live now.

    Answers come from identifier claims only; a property value that was never
    recorded as a claim in the namespace does not resolve. Every submitted
    value is returned. An identifier that names several live entities is
    `ambiguous` and reports all of them. Entities the caller cannot read are
    omitted, so a hidden entity cannot be probed for: its identifier is reported
    `unresolved` like any other without a match.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        q (str): The JSON request body of the equivalent POST, base64url-encoded without padding.
            Encode the body canonically (sorted keys, no whitespace) so equal reads share one cache
            entry.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | HTTPValidationError | IdentifierResolveResponse]
    """

    kwargs = _get_kwargs(
        token=token,
        q=q,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    q: str,
    project_id: None | str | Unset = UNSET,
) -> Any | HTTPValidationError | IdentifierResolveResponse | None:
    """Public App Resolve Identifiers

     Find the entities that answer to source identifiers, following merges.

    When identity resolution merges entities, the survivor keeps one value per
    identifier property, but records elsewhere may still name a merged member
    by its old identifier. This reads the identifier claims (every identifier
    each entity ever carried, revoked claims excluded) and follows the active
    revision's merges on the caller's branch to the entity that is live now.

    Answers come from identifier claims only; a property value that was never
    recorded as a claim in the namespace does not resolve. Every submitted
    value is returned. An identifier that names several live entities is
    `ambiguous` and reports all of them. Entities the caller cannot read are
    omitted, so a hidden entity cannot be probed for: its identifier is reported
    `unresolved` like any other without a match.

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        q (str): The JSON request body of the equivalent POST, base64url-encoded without padding.
            Encode the body canonically (sorted keys, no whitespace) so equal reads share one cache
            entry.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | HTTPValidationError | IdentifierResolveResponse
    """

    return (
        await asyncio_detailed(
            token=token,
            client=client,
            q=q,
            project_id=project_id,
        )
    ).parsed
