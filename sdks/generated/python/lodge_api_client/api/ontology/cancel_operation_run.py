from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.operation_run_read import OperationRunRead
from ...models.operation_run_withdrawn import OperationRunWithdrawn
from ...types import UNSET, Response, Unset


def _get_kwargs(
    run_id: UUID,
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
        "method": "post",
        "url": "/api/ontology/operation-runs/{run_id}/cancel".format(
            run_id=quote(str(run_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | OperationRunRead | OperationRunWithdrawn | None:
    if response.status_code == 200:

        def _parse_response_200(data: object) -> OperationRunRead | OperationRunWithdrawn:
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                response_200_type_0 = OperationRunRead.from_dict(data)

                return response_200_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            if not isinstance(data, dict):
                raise TypeError()
            response_200_type_1 = OperationRunWithdrawn.from_dict(data)

            return response_200_type_1

        response_200 = _parse_response_200(response.json())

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
) -> Response[HTTPValidationError | OperationRunRead | OperationRunWithdrawn]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | OperationRunRead | OperationRunWithdrawn]:
    """Cancel Run

    Args:
        run_id (UUID):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | OperationRunRead | OperationRunWithdrawn]
    """

    kwargs = _get_kwargs(
        run_id=run_id,
        project_id=project_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | OperationRunRead | OperationRunWithdrawn | None:
    """Cancel Run

    Args:
        run_id (UUID):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | OperationRunRead | OperationRunWithdrawn
    """

    return sync_detailed(
        run_id=run_id,
        client=client,
        project_id=project_id,
    ).parsed


async def asyncio_detailed(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> Response[HTTPValidationError | OperationRunRead | OperationRunWithdrawn]:
    """Cancel Run

    Args:
        run_id (UUID):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | OperationRunRead | OperationRunWithdrawn]
    """

    kwargs = _get_kwargs(
        run_id=run_id,
        project_id=project_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    run_id: UUID,
    *,
    client: AuthenticatedClient,
    project_id: None | Unset | UUID = UNSET,
) -> HTTPValidationError | OperationRunRead | OperationRunWithdrawn | None:
    """Cancel Run

    Args:
        run_id (UUID):
        project_id (None | Unset | UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | OperationRunRead | OperationRunWithdrawn
    """

    return (
        await asyncio_detailed(
            run_id=run_id,
            client=client,
            project_id=project_id,
        )
    ).parsed
