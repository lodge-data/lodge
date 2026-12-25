from http import HTTPStatus
from typing import Any, cast
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.effective_ontology_read import EffectiveOntologyRead
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    token: str,
    *,
    with_edit_locks: bool | Unset = False,
    project_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["with_edit_locks"] = with_edit_locks

    json_project_id: None | str | Unset
    if isinstance(project_id, Unset):
        json_project_id = UNSET
    else:
        json_project_id = project_id
    params["project_id"] = json_project_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/public-apps/{token}/ontology/effective".format(
            token=quote(str(token), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Any | EffectiveOntologyRead | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = EffectiveOntologyRead.from_dict(response.json())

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
) -> Response[Any | EffectiveOntologyRead | HTTPValidationError]:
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
    with_edit_locks: bool | Unset = False,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | EffectiveOntologyRead | HTTPValidationError]:
    """Public App Effective Ontology

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        with_edit_locks (bool | Unset): Add read_only_reason to each entity property that Lodge
            cannot edit now because its source can never take the edit (a computed column, a record of
            a past event) or a setting must be reviewed first. Forms show those properties read-only
            with the reason. An edit waiting only on an edit permission, a reconnect or a column to
            pick is saved and queued, so it is not locked. Default: False.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EffectiveOntologyRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        with_edit_locks=with_edit_locks,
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
    with_edit_locks: bool | Unset = False,
    project_id: None | str | Unset = UNSET,
) -> Any | EffectiveOntologyRead | HTTPValidationError | None:
    """Public App Effective Ontology

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        with_edit_locks (bool | Unset): Add read_only_reason to each entity property that Lodge
            cannot edit now because its source can never take the edit (a computed column, a record of
            a past event) or a setting must be reviewed first. Forms show those properties read-only
            with the reason. An edit waiting only on an edit permission, a reconnect or a column to
            pick is saved and queued, so it is not locked. Default: False.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EffectiveOntologyRead | HTTPValidationError
    """

    return sync_detailed(
        token=token,
        client=client,
        with_edit_locks=with_edit_locks,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    with_edit_locks: bool | Unset = False,
    project_id: None | str | Unset = UNSET,
) -> Response[Any | EffectiveOntologyRead | HTTPValidationError]:
    """Public App Effective Ontology

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        with_edit_locks (bool | Unset): Add read_only_reason to each entity property that Lodge
            cannot edit now because its source can never take the edit (a computed column, a record of
            a past event) or a setting must be reviewed first. Forms show those properties read-only
            with the reason. An edit waiting only on an edit permission, a reconnect or a column to
            pick is saved and queued, so it is not locked. Default: False.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[Any | EffectiveOntologyRead | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        token=token,
        with_edit_locks=with_edit_locks,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    token: str,
    *,
    client: AuthenticatedClient | Client,
    with_edit_locks: bool | Unset = False,
    project_id: None | str | Unset = UNSET,
) -> Any | EffectiveOntologyRead | HTTPValidationError | None:
    """Public App Effective Ontology

    Args:
        token (str): The external app's public app id (lapp_...), or a hosted app's link token
            (exapp_...).
        with_edit_locks (bool | Unset): Add read_only_reason to each entity property that Lodge
            cannot edit now because its source can never take the edit (a computed column, a record of
            a past event) or a setting must be reviewed first. Forms show those properties read-only
            with the reason. An edit waiting only on an edit permission, a reconnect or a column to
            pick is saved and queued, so it is not locked. Default: False.
        project_id (None | str | Unset): A source project this app reads. Omitted, the read is of
            the project the app was published from.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Any | EffectiveOntologyRead | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            token=token,
            client=client,
            with_edit_locks=with_edit_locks,
            project_id=project_id,
        )
    ).parsed
