from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.create_transform_from_template_body_type_0 import CreateTransformFromTemplateBodyType0
from ...models.http_validation_error import HTTPValidationError
from ...models.transform_read import TransformRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    template_id: str,
    *,
    body: CreateTransformFromTemplateBodyType0 | None | Unset = UNSET,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}
    if not isinstance(x_lodge_library_folder, Unset):
        headers["X-Lodge-Library-Folder"] = x_lodge_library_folder

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/projects/{project_id}/transforms/from-template/{template_id}".format(
            project_id=quote(str(project_id), safe=""),
            template_id=quote(str(template_id), safe=""),
        ),
    }

    if not isinstance(body, Unset):
        if isinstance(body, CreateTransformFromTemplateBodyType0):
            _kwargs["json"] = body.to_dict()
        else:
            _kwargs["json"] = body

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | TransformRead | None:
    if response.status_code == 201:
        response_201 = TransformRead.from_dict(response.json())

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
) -> Response[HTTPValidationError | TransformRead]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    project_id: UUID,
    template_id: str,
    *,
    client: AuthenticatedClient,
    body: CreateTransformFromTemplateBodyType0 | None | Unset = UNSET,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[HTTPValidationError | TransformRead]:
    """Instantiate From Template

     Clone a template into a project as a new Transform.

        ``input_bindings`` maps each input slot name (e.g. ``"src"``,
        ``"left"``, ``"right"``) to the id of a DataTable in this
        project. For SQL templates with ``sql_placeholder`` on their
        input slots, the corresponding placeholder string in the
        source_code is replaced with the DataTable's ``pg_table_name``
        so the transform can be run immediately. Slots omitted from
        ``input_bindings`` keep their placeholder strings and will
        fail at execution time with an actionable error.

    Auto-generates a unique display_name within the project
    (template title + numeric suffix on collision) so a one-
    click clone never bounces off the unique constraint. The
    operator can rename the clone with the normal PATCH endpoint.

    Args:
        project_id (UUID):
        template_id (str):
        x_lodge_library_folder (UUID | Unset):
        body (CreateTransformFromTemplateBodyType0 | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TransformRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        template_id=template_id,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    template_id: str,
    *,
    client: AuthenticatedClient,
    body: CreateTransformFromTemplateBodyType0 | None | Unset = UNSET,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> HTTPValidationError | TransformRead | None:
    """Instantiate From Template

     Clone a template into a project as a new Transform.

        ``input_bindings`` maps each input slot name (e.g. ``"src"``,
        ``"left"``, ``"right"``) to the id of a DataTable in this
        project. For SQL templates with ``sql_placeholder`` on their
        input slots, the corresponding placeholder string in the
        source_code is replaced with the DataTable's ``pg_table_name``
        so the transform can be run immediately. Slots omitted from
        ``input_bindings`` keep their placeholder strings and will
        fail at execution time with an actionable error.

    Auto-generates a unique display_name within the project
    (template title + numeric suffix on collision) so a one-
    click clone never bounces off the unique constraint. The
    operator can rename the clone with the normal PATCH endpoint.

    Args:
        project_id (UUID):
        template_id (str):
        x_lodge_library_folder (UUID | Unset):
        body (CreateTransformFromTemplateBodyType0 | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TransformRead
    """

    return sync_detailed(
        project_id=project_id,
        template_id=template_id,
        client=client,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    template_id: str,
    *,
    client: AuthenticatedClient,
    body: CreateTransformFromTemplateBodyType0 | None | Unset = UNSET,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> Response[HTTPValidationError | TransformRead]:
    """Instantiate From Template

     Clone a template into a project as a new Transform.

        ``input_bindings`` maps each input slot name (e.g. ``"src"``,
        ``"left"``, ``"right"``) to the id of a DataTable in this
        project. For SQL templates with ``sql_placeholder`` on their
        input slots, the corresponding placeholder string in the
        source_code is replaced with the DataTable's ``pg_table_name``
        so the transform can be run immediately. Slots omitted from
        ``input_bindings`` keep their placeholder strings and will
        fail at execution time with an actionable error.

    Auto-generates a unique display_name within the project
    (template title + numeric suffix on collision) so a one-
    click clone never bounces off the unique constraint. The
    operator can rename the clone with the normal PATCH endpoint.

    Args:
        project_id (UUID):
        template_id (str):
        x_lodge_library_folder (UUID | Unset):
        body (CreateTransformFromTemplateBodyType0 | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | TransformRead]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        template_id=template_id,
        body=body,
        x_lodge_library_folder=x_lodge_library_folder,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    template_id: str,
    *,
    client: AuthenticatedClient,
    body: CreateTransformFromTemplateBodyType0 | None | Unset = UNSET,
    x_lodge_library_folder: UUID | Unset = UNSET,
) -> HTTPValidationError | TransformRead | None:
    """Instantiate From Template

     Clone a template into a project as a new Transform.

        ``input_bindings`` maps each input slot name (e.g. ``"src"``,
        ``"left"``, ``"right"``) to the id of a DataTable in this
        project. For SQL templates with ``sql_placeholder`` on their
        input slots, the corresponding placeholder string in the
        source_code is replaced with the DataTable's ``pg_table_name``
        so the transform can be run immediately. Slots omitted from
        ``input_bindings`` keep their placeholder strings and will
        fail at execution time with an actionable error.

    Auto-generates a unique display_name within the project
    (template title + numeric suffix on collision) so a one-
    click clone never bounces off the unique constraint. The
    operator can rename the clone with the normal PATCH endpoint.

    Args:
        project_id (UUID):
        template_id (str):
        x_lodge_library_folder (UUID | Unset):
        body (CreateTransformFromTemplateBodyType0 | None | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | TransformRead
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            template_id=template_id,
            client=client,
            body=body,
            x_lodge_library_folder=x_lodge_library_folder,
        )
    ).parsed
