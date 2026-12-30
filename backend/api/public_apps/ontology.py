"""The read-only ontology surface a published app's visitors reach.

The same reads the App Workspace bridge forwards for a signed-in viewer, served
by the same handlers (``wrapping``), under ``/public-apps/{token}``: the
ontology reads and the type definitions the embedded network pane styles
nodes with.
Nothing that writes, uploads, reaches the network or calls a capability is
registered here, so no such request can be routed at all. The operational
projection is a governed read of the viewer's records, states and related
entities. Authenticated operations use the separate publication-bound operation transport.

Each read-only POST is also served as a GET whose body travels in ``q`` (see
``wrapping.public_variant``), the form a browser or CDN can cache.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException

from backend.api.admin_entity import types as entity_types_api
from backend.api.assets import avatars as avatars_api
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology import dependencies as dependencies_api
from backend.api.ontology import entities as entities_api
from backend.api.ontology import entity_batch as entity_batch_api
from backend.api.ontology import entity_list as entity_list_api
from backend.api.ontology import entity_provenance as entity_provenance_api
from backend.api.ontology import entity_query as entity_query_api
from backend.api.ontology import entity_relationships as entity_relationships_api
from backend.api.ontology import entity_relationships_batch as entity_relationships_batch_api
from backend.api.ontology import entity_timeseries as entity_timeseries_api
from backend.api.ontology import identifier_resolve as identifier_resolve_api
from backend.api.ontology import operations_runtime as operations_runtime_api
from backend.api.ontology import relationship_traverse as relationship_traverse_api
from backend.api.projects import ontology as project_ontology_api
from backend.api.public_apps.reads import PUBLIC_APP_PREFIX, PublicRead, register_reads
from backend.api.public_apps.scope import PublicAppRequest, readable_project
from backend.api.public_apps.type_limits import TypeRule
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_admission import hidden_ids

router = APIRouter(prefix=PUBLIC_APP_PREFIX, tags=["public-apps"])

ENTITY_DETAIL_WITHHELD = (
    "sources",
    "property_provenance",
    "property_provenance_summary_status",
    "proposal_counts",
    "resolution_state",
    "merged_member_names",
)

_AVATAR_NOT_FOUND = "Asset not found."


def public_resolved_project(app: PublicAppRequest, call: Mapping[str, Any], project: UUID) -> None:
    if call.get("resolved_project_id") is not None:
        readable_project(app, call["resolved_project_id"])


def public_entity_avatar(app: PublicAppRequest, call: Mapping[str, Any], project: UUID) -> None:
    """Serve an entity's picture only where the entity itself may be read.

    The signed-in avatar route checks project access, which is enough for a
    member, who reads entities through row-level security anyway. A visitor's
    gate is this: an entity the viewer may not read, or whose ``embed``
    requirement withholds it from public release, keeps its picture too.
    """

    principal = app.principal
    # The project the visitor named (the app's own, or an approved source).
    project_id = project
    with get_session() as session:
        verify_project_capability(session, project_id, principal, "ontology.data.read")
        entity = session.get(Entity, call["asset_id"])
        if (
            entity is None
            or entity.project_id != project_id
            or entity.archived_at is not None
            or hidden_ids(session, project_id, AssetKind.ENTITY, [entity.id])
        ):
            raise HTTPException(status_code=404, detail=_AVATAR_NOT_FOUND)


# Static paths first: ``/entities/{entity_id}`` must not swallow ``/entities/page``.
PUBLIC_ONTOLOGY_READS: tuple[PublicRead, ...] = (
    PublicRead(
        "/ontology/operational-runtime",
        operations_runtime_api.router,
        operations_runtime_api.get_operational_runtime,
        "public_app_operational_runtime",
        types=TypeRule(types=("entity_type",), needs_type=True),
        cached=True,
    ),
    PublicRead(
        "/projects/{project_id}/ontology/effective",
        project_ontology_api.router,
        project_ontology_api.get_effective,
        "public_app_effective_ontology",
        types=TypeRule(),
    ),
    PublicRead(
        "/admin/entity-types",
        entity_types_api.router,
        entity_types_api.list_,
        "public_app_entity_types",
        types=TypeRule(lists_definitions=True),
        # Type definitions only: operation types are the operations plane, and
        # retired types are governance history.
        fixed={"include_operations": False, "include_deprecated": False},
    ),
    PublicRead(
        "/ontology/dependencies",
        dependencies_api.router,
        dependencies_api.read_dependencies,
        "public_app_ontology_dependencies",
        body="body",
    ),
    PublicRead(
        "/ontology/entities",
        entity_list_api.router,
        entity_list_api.list_entities,
        "public_app_list_entities",
        types=TypeRule(types=("entity_type",), needs_type=True),
    ),
    PublicRead(
        "/ontology/entities/page",
        entity_query_api.router,
        entity_query_api.page_entities,
        "public_app_page_entities",
        types=TypeRule(
            types=("entity_type", "related_entity_type"), needs_type=True, id_lists=("entity_ids",)
        ),
        body="selection",
        cached=True,
    ),
    PublicRead(
        "/ontology/entities/batch",
        entity_query_api.router,
        entity_query_api.batch_entities,
        "public_app_batch_entities",
        types=TypeRule(id_lists=("entity_ids",)),
        body="body",
    ),
    PublicRead(
        "/ontology/entities/relationships/batch",
        entity_relationships_batch_api.router,
        entity_relationships_batch_api.batch_entity_relationships,
        "public_app_batch_entity_relationships",
        types=TypeRule(id_lists=("entity_ids",)),
        body="body",
    ),
    PublicRead(
        "/ontology/entities/timeseries-snapshot/batch",
        entity_batch_api.router,
        entity_batch_api.batch_entity_timeseries_snapshot,
        "public_app_batch_entity_timeseries_snapshot",
        types=TypeRule(types=("entity_type",), needs_type=True, id_lists=("entity_ids",)),
        body="body",
    ),
    PublicRead(
        "/ontology/relationships/traverse",
        relationship_traverse_api.router,
        relationship_traverse_api.traverse_relationships,
        "public_app_traverse_relationships",
        types=TypeRule(id_lists=("start_entity_ids",)),
        body="body",
    ),
    PublicRead(
        "/ontology/identifiers/resolve",
        identifier_resolve_api.router,
        identifier_resolve_api.resolve_identifiers,
        "public_app_resolve_identifiers",
        types=TypeRule(types=("entity_type",)),
        body="body",
    ),
    PublicRead(
        "/ontology/entities/facets",
        entities_api.router,
        entities_api.get_entity_facets,
        "public_app_entity_facets",
    ),
    PublicRead(
        "/ontology/entities/property-values",
        entities_api.router,
        entities_api.get_entity_property_values,
        "public_app_entity_property_values",
    ),
    PublicRead(
        "/ontology/relationships",
        entity_relationships_api.router,
        entity_relationships_api.list_relationships,
        "public_app_list_relationships",
        types=TypeRule(),
        cached=True,
    ),
    PublicRead(
        "/ontology/entities/{entity_id}",
        entities_api.router,
        entities_api.get_entity,
        "public_app_get_entity",
        types=TypeRule(ids=("entity_id",)),
        # Source titles, locators and curation state describe the project's
        # documents and review work, not the entity; a visitor sees neither.
        omit=ENTITY_DETAIL_WITHHELD,
        guard=public_resolved_project,
    ),
    PublicRead(
        "/ontology/entities/{entity_id}/document-citations",
        entity_provenance_api.router,
        entity_provenance_api.get_entity_document_citations,
        "public_app_entity_document_citations",
        types=TypeRule(ids=("entity_id",)),
    ),
    PublicRead(
        "/ontology/entities/{entity_id}/relationships",
        entity_relationships_api.router,
        entity_relationships_api.get_entity_relationships,
        "public_app_entity_relationships",
        types=TypeRule(ids=("entity_id",)),
    ),
    PublicRead(
        "/ontology/entities/{entity_id}/computed-values",
        entity_provenance_api.router,
        entity_provenance_api.get_entity_computed_values,
        "public_app_entity_computed_values",
        types=TypeRule(ids=("entity_id",)),
        # A visitor learns which inputs changed and what to run again, never
        # the parameters a member supplied to the run.
        fixed={"include_rerun_parameters": False},
    ),
    PublicRead(
        "/ontology/entities/{entity_id}/timeseries",
        entity_timeseries_api.router,
        entity_timeseries_api.list_entity_timeseries_properties,
        "public_app_entity_timeseries_properties",
        types=TypeRule(ids=("entity_id",)),
    ),
    PublicRead(
        "/ontology/entities/{entity_id}/timeseries/{property_name}",
        entity_timeseries_api.router,
        entity_timeseries_api.get_entity_timeseries,
        "public_app_entity_timeseries",
        types=TypeRule(ids=("entity_id",)),
    ),
    PublicRead(
        "/assets/entity/{asset_id}/avatar",
        avatars_api.router,
        avatars_api.serve_asset_avatar,
        "public_app_entity_avatar",
        types=TypeRule(ids=("asset_id",)),
        # The publication confines the project and the guard checks the record,
        # so the signed-in route's own project check does not apply here.
        fixed={"asset_kind": AssetKind.ENTITY, "named_project_id": None},
        guard=public_entity_avatar,
    ),
)

register_reads(router, PUBLIC_ONTOLOGY_READS)

__all__ = ["ENTITY_DETAIL_WITHHELD", "PUBLIC_ONTOLOGY_READS", "router"]
