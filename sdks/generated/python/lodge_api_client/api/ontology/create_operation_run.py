from http import HTTPStatus
from typing import Any
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.operation_run_create import OperationRunCreate
from ...models.operation_run_read import OperationRunRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    body: OperationRunCreate,
    project_id: None | Unset | UUID = UNSET,
    idempotency_key: None | str | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(idempotency_key, Unset):
        headers["Idempotency-Key"] = idempotency_key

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
        "url": "/api/ontology/operation-runs",
        "params": params,
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | OperationRunRead | None:
    if response.status_code == 201:
        response_201 = OperationRunRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | OperationRunRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: OperationRunCreate,
    project_id: None | Unset | UUID = UNSET,
    idempotency_key: None | str | Unset = UNSET,
) -> Response[HTTPValidationError | OperationRunRead]:
    """Post Operation Run

    Args:
        project_id (None | Unset | UUID):
        idempotency_key (None | str | Unset): Makes the request safe to retry. Re-sending the same
            key with the same request returns the run it created, in its current status, and executes
            nothing again. The same key with a different request is a 409. Scoped to the project and
            the caller.
        body (OperationRunCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | OperationRunRead]
    """

    kwargs = _get_kwargs(
        body=body,
        project_id=project_id,
        idempotency_key=idempotency_key,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: OperationRunCreate,
    project_id: None | Unset | UUID = UNSET,
    idempotency_key: None | str | Unset = UNSET,
) -> HTTPValidationError | OperationRunRead | None:
    """Post Operation Run

    Args:
        project_id (None | Unset | UUID):
        idempotency_key (None | str | Unset): Makes the request safe to retry. Re-sending the same
            key with the same request returns the run it created, in its current status, and executes
            nothing again. The same key with a different request is a 409. Scoped to the project and
            the caller.
        body (OperationRunCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | OperationRunRead
    """

    return sync_detailed(
        client=client,
        body=body,
        project_id=project_id,
        idempotency_key=idempotency_key,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: OperationRunCreate,
    project_id: None | Unset | UUID = UNSET,
    idempotency_key: None | str | Unset = UNSET,
) -> Response[HTTPValidationError | OperationRunRead]:
    """Post Operation Run

    Args:
        project_id (None | Unset | UUID):
        idempotency_key (None | str | Unset): Makes the request safe to retry. Re-sending the same
            key with the same request returns the run it created, in its current status, and executes
            nothing again. The same key with a different request is a 409. Scoped to the project and
            the caller.
        body (OperationRunCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | OperationRunRead]
    """

    kwargs = _get_kwargs(
        body=body,
        project_id=project_id,
        idempotency_key=idempotency_key,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: OperationRunCreate,
    project_id: None | Unset | UUID = UNSET,
    idempotency_key: None | str | Unset = UNSET,
) -> HTTPValidationError | OperationRunRead | None:
    """Post Operation Run

    Args:
        project_id (None | Unset | UUID):
        idempotency_key (None | str | Unset): Makes the request safe to retry. Re-sending the same
            key with the same request returns the run it created, in its current status, and executes
            nothing again. The same key with a different request is a 409. Scoped to the project and
            the caller.
        body (OperationRunCreate):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | OperationRunRead
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
            project_id=project_id,
            idempotency_key=idempotency_key,
        )
    ).parsed
