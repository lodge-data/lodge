from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.public_app_access_test import PublicAppAccessTest
from ...models.public_app_access_test_result import PublicAppAccessTestResult
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    body: PublicAppAccessTest,
    external_app_id: None | Unset | UUID = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    params: dict[str, Any] = {}

    json_external_app_id: None | str | Unset
    if isinstance(external_app_id, Unset):
        json_external_app_id = UNSET
    elif isinstance(external_app_id, UUID):
        json_external_app_id = str(external_app_id)
    else:
        json_external_app_id = external_app_id
    params["external_app_id"] = json_external_app_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/external-apps/access/test".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | PublicAppAccessTestResult | None:
    if response.status_code == 200:
        response_200 = PublicAppAccessTestResult.from_dict(response.json())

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
) -> Response[HTTPValidationError | PublicAppAccessTestResult]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppAccessTest,
    external_app_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | PublicAppAccessTestResult]:
    """Test External App Access

     Derive and fetch what the settings name, without saving them.

    ``external_app_id`` names a registered app whose stored shared secret may
    stand in for one that is not re-entered.

    Args:
        project_id (UUID):
        external_app_id (None | Unset | UUID):
        body (PublicAppAccessTest): Settings to try. Leave the key location out to use what the
            preset derives.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | PublicAppAccessTestResult]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        body=body,
        external_app_id=external_app_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppAccessTest,
    external_app_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | PublicAppAccessTestResult | None:
    """Test External App Access

     Derive and fetch what the settings name, without saving them.

    ``external_app_id`` names a registered app whose stored shared secret may
    stand in for one that is not re-entered.

    Args:
        project_id (UUID):
        external_app_id (None | Unset | UUID):
        body (PublicAppAccessTest): Settings to try. Leave the key location out to use what the
            preset derives.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | PublicAppAccessTestResult
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        body=body,
        external_app_id=external_app_id,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppAccessTest,
    external_app_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | PublicAppAccessTestResult]:
    """Test External App Access

     Derive and fetch what the settings name, without saving them.

    ``external_app_id`` names a registered app whose stored shared secret may
    stand in for one that is not re-entered.

    Args:
        project_id (UUID):
        external_app_id (None | Unset | UUID):
        body (PublicAppAccessTest): Settings to try. Leave the key location out to use what the
            preset derives.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | PublicAppAccessTestResult]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        body=body,
        external_app_id=external_app_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    body: PublicAppAccessTest,
    external_app_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | PublicAppAccessTestResult | None:
    """Test External App Access

     Derive and fetch what the settings name, without saving them.

    ``external_app_id`` names a registered app whose stored shared secret may
    stand in for one that is not re-entered.

    Args:
        project_id (UUID):
        external_app_id (None | Unset | UUID):
        body (PublicAppAccessTest): Settings to try. Leave the key location out to use what the
            preset derives.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | PublicAppAccessTestResult
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            body=body,
            external_app_id=external_app_id,
        )
    ).parsed
