from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.http_validation_error import HTTPValidationError
from ...models.tabular_ontology_mapping_read import TabularOntologyMappingRead
from ...types import UNSET, Response, Unset


def _get_kwargs(
    project_id: UUID,
    *,
    datatable_id: None | Unset | UUID = UNSET,
    include_archived: bool | Unset = False,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_datatable_id: None | str | Unset
    if isinstance(datatable_id, Unset):
        json_datatable_id = UNSET
    elif isinstance(datatable_id, UUID):
        json_datatable_id = str(datatable_id)
    else:
        json_datatable_id = datatable_id
    params["datatable_id"] = json_datatable_id

    params["include_archived"] = include_archived

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/projects/{project_id}/ontology/tabular/mappings".format(
            project_id=quote(str(project_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> HTTPValidationError | list[TabularOntologyMappingRead] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = TabularOntologyMappingRead.from_dict(response_200_item_data)

            response_200.append(response_200_item)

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
) -> Response[HTTPValidationError | list[TabularOntologyMappingRead]]:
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
    datatable_id: None | Unset | UUID = UNSET,
    include_archived: bool | Unset = False,
) -> Response[HTTPValidationError | list[TabularOntologyMappingRead]]:
    """List Tabular Ontology Mappings

    Args:
        project_id (UUID):
        datatable_id (None | Unset | UUID):
        include_archived (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[TabularOntologyMappingRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        datatable_id=datatable_id,
        include_archived=include_archived,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    datatable_id: None | Unset | UUID = UNSET,
    include_archived: bool | Unset = False,
) -> HTTPValidationError | list[TabularOntologyMappingRead] | None:
    """List Tabular Ontology Mappings

    Args:
        project_id (UUID):
        datatable_id (None | Unset | UUID):
        include_archived (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[TabularOntologyMappingRead]
    """

    return sync_detailed(
        project_id=project_id,
        client=client,
        datatable_id=datatable_id,
        include_archived=include_archived,
    ).parsed


async def asyncio_detailed(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    datatable_id: None | Unset | UUID = UNSET,
    include_archived: bool | Unset = False,
) -> Response[HTTPValidationError | list[TabularOntologyMappingRead]]:
    """List Tabular Ontology Mappings

    Args:
        project_id (UUID):
        datatable_id (None | Unset | UUID):
        include_archived (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[HTTPValidationError | list[TabularOntologyMappingRead]]
    """

    kwargs = _get_kwargs(
        project_id=project_id,
        datatable_id=datatable_id,
        include_archived=include_archived,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    project_id: UUID,
    *,
    client: AuthenticatedClient,
    datatable_id: None | Unset | UUID = UNSET,
    include_archived: bool | Unset = False,
) -> HTTPValidationError | list[TabularOntologyMappingRead] | None:
    """List Tabular Ontology Mappings

    Args:
        project_id (UUID):
        datatable_id (None | Unset | UUID):
        include_archived (bool | Unset):  Default: False.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        HTTPValidationError | list[TabularOntologyMappingRead]
    """

    return (
        await asyncio_detailed(
            project_id=project_id,
            client=client,
            datatable_id=datatable_id,
            include_archived=include_archived,
        )
    ).parsed
