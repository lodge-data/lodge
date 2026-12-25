from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.ontology_catalog import OntologyCatalog
from ...types import Response


def _get_kwargs() -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/ontology/catalog",
    }

    return _kwargs


def _parse_response(*, client: AuthenticatedClient | Client, response: httpx.Response) -> OntologyCatalog | None:
    if response.status_code == 200:
        response_200 = OntologyCatalog.from_dict(response.json())

        return response_200

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(*, client: AuthenticatedClient | Client, response: httpx.Response) -> Response[OntologyCatalog]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
) -> Response[OntologyCatalog]:
    """Get Ontology Catalog

     List entity and relationship types from every project you can read.

    Types are grouped by owning project and read from each project's Main, whatever
    branch the request carries. Use a type from another project by addressing that
    project: pass its `project_id` to the entity routes. Nothing is imported or
    referenced, and the listing grants nothing beyond what you can already read.
    Entity counts come through row-level security, so they count only the records
    you can read. The catalog covers one tenant: yours, or the one named by `X-Tenant-Id`.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[OntologyCatalog]
    """

    kwargs = _get_kwargs()

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
) -> OntologyCatalog | None:
    """Get Ontology Catalog

     List entity and relationship types from every project you can read.

    Types are grouped by owning project and read from each project's Main, whatever
    branch the request carries. Use a type from another project by addressing that
    project: pass its `project_id` to the entity routes. Nothing is imported or
    referenced, and the listing grants nothing beyond what you can already read.
    Entity counts come through row-level security, so they count only the records
    you can read. The catalog covers one tenant: yours, or the one named by `X-Tenant-Id`.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        OntologyCatalog
    """

    return sync_detailed(
        client=client,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
) -> Response[OntologyCatalog]:
    """Get Ontology Catalog

     List entity and relationship types from every project you can read.

    Types are grouped by owning project and read from each project's Main, whatever
    branch the request carries. Use a type from another project by addressing that
    project: pass its `project_id` to the entity routes. Nothing is imported or
    referenced, and the listing grants nothing beyond what you can already read.
    Entity counts come through row-level security, so they count only the records
    you can read. The catalog covers one tenant: yours, or the one named by `X-Tenant-Id`.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[OntologyCatalog]
    """

    kwargs = _get_kwargs()

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
) -> OntologyCatalog | None:
    """Get Ontology Catalog

     List entity and relationship types from every project you can read.

    Types are grouped by owning project and read from each project's Main, whatever
    branch the request carries. Use a type from another project by addressing that
    project: pass its `project_id` to the entity routes. Nothing is imported or
    referenced, and the listing grants nothing beyond what you can already read.
    Entity counts come through row-level security, so they count only the records
    you can read. The catalog covers one tenant: yours, or the one named by `X-Tenant-Id`.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        OntologyCatalog
    """

    return (
        await asyncio_detailed(
            client=client,
        )
    ).parsed
