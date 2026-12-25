from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.model_bundle_job_read import ModelBundleJobRead
from ...types import Response


def _get_kwargs(
    model_id: UUID,
    job_id: UUID,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/models/{model_id}/bundle-jobs/{job_id}".format(
            model_id=quote(str(model_id), safe=""),
            job_id=quote(str(job_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | ModelBundleJobRead | None:
    if response.status_code == 200:
        response_200 = ModelBundleJobRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | ModelBundleJobRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    model_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | ModelBundleJobRead]:
    """Get Model Bundle Job

     The state of a job the caller queued, with the version or revision it produced.

    Args:
        model_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ModelBundleJobRead]
    """

    kwargs = _get_kwargs(
        model_id=model_id,
        job_id=job_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    model_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | ModelBundleJobRead | None:
    """Get Model Bundle Job

     The state of a job the caller queued, with the version or revision it produced.

    Args:
        model_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ModelBundleJobRead
    """

    return sync_detailed(
        model_id=model_id,
        job_id=job_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    model_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> Response[HTTPValidationError | ModelBundleJobRead]:
    """Get Model Bundle Job

     The state of a job the caller queued, with the version or revision it produced.

    Args:
        model_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ModelBundleJobRead]
    """

    kwargs = _get_kwargs(
        model_id=model_id,
        job_id=job_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    model_id: UUID,
    job_id: UUID,
    *,
    client: AuthenticatedClient,
) -> HTTPValidationError | ModelBundleJobRead | None:
    """Get Model Bundle Job

     The state of a job the caller queued, with the version or revision it produced.

    Args:
        model_id (UUID):
        job_id (UUID):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ModelBundleJobRead
    """

    return (
        await asyncio_detailed(
            model_id=model_id,
            job_id=job_id,
            client=client,
        )
    ).parsed
