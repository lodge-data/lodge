from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.model_bundle_job_read import ModelBundleJobRead
from ...models.model_version_artifact_create import ModelVersionArtifactCreate
from ...types import Response


def _get_kwargs(
    model_id: UUID,
    *,
    body: ModelVersionArtifactCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/models/{model_id}/versions/from-file".format(
            model_id=quote(str(model_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | ModelBundleJobRead | None:
    if response.status_code == 202:
        response_202 = ModelBundleJobRead.from_dict(response.json())

        return response_202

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
    *,
    client: AuthenticatedClient,
    body: ModelVersionArtifactCreate,
) -> Response[HTTPValidationError | ModelBundleJobRead]:
    """Register Version From File

     Queue registering an uploaded code bundle as a candidate version of a video events model.

    The caller must be able to train the model and read the file's bytes. The job copies the
    file's current bytes, so later changes to the project file cannot alter the version. Poll
    the returned job until it ends; on success it names the new version.

    Args:
        model_id (UUID):
        body (ModelVersionArtifactCreate): Register a candidate version from a code bundle
            uploaded as a project file.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ModelBundleJobRead]
    """

    kwargs = _get_kwargs(
        model_id=model_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    model_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ModelVersionArtifactCreate,
) -> HTTPValidationError | ModelBundleJobRead | None:
    """Register Version From File

     Queue registering an uploaded code bundle as a candidate version of a video events model.

    The caller must be able to train the model and read the file's bytes. The job copies the
    file's current bytes, so later changes to the project file cannot alter the version. Poll
    the returned job until it ends; on success it names the new version.

    Args:
        model_id (UUID):
        body (ModelVersionArtifactCreate): Register a candidate version from a code bundle
            uploaded as a project file.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ModelBundleJobRead
    """

    return sync_detailed(
        model_id=model_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    model_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ModelVersionArtifactCreate,
) -> Response[HTTPValidationError | ModelBundleJobRead]:
    """Register Version From File

     Queue registering an uploaded code bundle as a candidate version of a video events model.

    The caller must be able to train the model and read the file's bytes. The job copies the
    file's current bytes, so later changes to the project file cannot alter the version. Poll
    the returned job until it ends; on success it names the new version.

    Args:
        model_id (UUID):
        body (ModelVersionArtifactCreate): Register a candidate version from a code bundle
            uploaded as a project file.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | ModelBundleJobRead]
    """

    kwargs = _get_kwargs(
        model_id=model_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    model_id: UUID,
    *,
    client: AuthenticatedClient,
    body: ModelVersionArtifactCreate,
) -> HTTPValidationError | ModelBundleJobRead | None:
    """Register Version From File

     Queue registering an uploaded code bundle as a candidate version of a video events model.

    The caller must be able to train the model and read the file's bytes. The job copies the
    file's current bytes, so later changes to the project file cannot alter the version. Poll
    the returned job until it ends; on success it names the new version.

    Args:
        model_id (UUID):
        body (ModelVersionArtifactCreate): Register a candidate version from a code bundle
            uploaded as a project file.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | ModelBundleJobRead
    """

    return (
        await asyncio_detailed(
            model_id=model_id,
            client=client,
            body=body,
        )
    ).parsed
