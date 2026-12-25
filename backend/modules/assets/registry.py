"""Asset kind registry — the single source of truth for asset metadata.

Every addressable asset kind registered here gains:

- a canonical enum value (:class:`AssetKind`)
- a SQLModel class reference (lazy-loaded to avoid import cycles)
- human-readable display strings (singular + plural)
- a frontend icon identifier
- a project-scope flag and URL template for the module's detail view
- discriminators (``creatable``, ``gallery_visible``, ``is_workspace``)
  that downstream systems use to decide where the asset surfaces

Workspace asset kinds (``is_workspace=True``) are :class:`WorkspaceModule`
instances defined in :mod:`backend.core.registry.workspaces`. Their
metadata lives co-located with the workspace's project resolver, state
schema, publish adapter factory, and snapshot recorder so each
workspace has a single canonical file. Non-workspace assets (entity,
datatable, document, network mapping) are constructed inline below.

Workspace modules are imported lazily on first registry access. This
keeps the asset-package init free of cycles when callers reach the
registry through ``backend.core.registry`` (which depends on
``backend.modules.assets.types`` for ``AssetModule``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from backend.modules.assets.types import AssetKind, AssetModule

if TYPE_CHECKING:
    import uuid

    from sqlmodel import Session, SQLModel


def _load_entity() -> "type[SQLModel]":
    from backend.models.knowledge.entities import Entity

    return Entity


def _load_relationship() -> "type[SQLModel]":
    from backend.models.knowledge.entities import EntityRelationship

    return EntityRelationship


def _load_connector() -> "type[SQLModel]":
    from backend.models.connectors.configs import ConnectorConfig

    return ConnectorConfig


def _load_datatable() -> "type[SQLModel]":
    from backend.models.tables.data_tables import DataTable

    return DataTable


def _load_model() -> "type[SQLModel]":
    from backend.models.modeling.lifecycle import ModelAsset

    return ModelAsset


def _load_document() -> "type[SQLModel]":
    from backend.models.documents.documents import Document

    return Document


def _load_web_corpus() -> "type[SQLModel]":
    from backend.models.web_corpus import WebCorpus

    return WebCorpus


def _load_ontology_operation_run() -> "type[SQLModel]":
    from backend.models.knowledge.ontology_operations import OntologyOperationRun

    return OntologyOperationRun


def _load_file() -> "type[SQLModel]":
    from backend.models.file_asset import FileAsset

    return FileAsset


def _load_video() -> "type[SQLModel]":
    from backend.models.video import VideoAsset

    return VideoAsset


def _load_tabular_ontology_mapping() -> "type[SQLModel]":
    from backend.models.tables.tabular_ontology import TabularOntologyMapping

    return TabularOntologyMapping


def _load_network_mapping() -> "type[SQLModel]":
    from backend.models.workspaces.network_mappings import NetworkMapping

    return NetworkMapping


def _load_network_graph_projection() -> "type[SQLModel]":
    from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

    return NetworkGraphProjection


def _load_conversation() -> "type[SQLModel]":
    # Registered as an AssetKind so the realtime endpoint's
    # ``model_for`` lookup resolves. Conversations are not a
    # workspace -- the launcher / gallery / capability surfaces all
    # ignore this entry, but ``backend.api.realtime`` needs it.
    from backend.models.communications.conversations import Conversation

    return Conversation


_ENTRIES: tuple[AssetModule, ...] | None = None
_BY_KIND: dict[AssetKind, AssetModule] | None = None
_BY_TABLE: dict[str, AssetModule] | None = None


def _build_entries() -> tuple[AssetModule, ...]:
    from backend.core.registry.workspaces import (
        APP_WORKSPACE_MODULE,
        DOCUMENT_WORKSPACE_MODULE,
        MODEL_STUDIO_MODULE,
        NETWORK_WORKSPACE_MODULE,
        ONTOLOGY_WORKSPACE_MODULE,
        PUBLISHED_DATASET_MODULE,
        SPREADSHEET_WORKSPACE_MODULE,
        TRANSFORM_MODULE,
        VIDEO_WORKSPACE_MODULE,
        WORKFLOW_AUTOMATION_MODULE,
    )
    from backend.core.registry.workspaces.ontology import LEGACY_ONTOLOGY_VIEWS

    return (
        LEGACY_ONTOLOGY_VIEWS,
        AssetModule(
            kind=AssetKind.ENTITY,
            table_name="entities",
            display_name="Entity",
            display_plural="Entities",
            icon="user-group",
            is_project_scoped=True,
            route_template="/projects/{project_id}/network?entity={asset_id}",
            model_loader=_load_entity,
            name_column="canonical_name",
            size_column="mention_count",
        ),
        AssetModule(
            kind=AssetKind.RELATIONSHIP,
            table_name="entity_relationships",
            display_name="Relationship",
            display_plural="Relationships",
            icon="link",
            is_project_scoped=True,
            route_template="/projects/{project_id}/network?relationship={asset_id}",
            model_loader=_load_relationship,
            name_column="relationship_type",
            gallery_visible=False,
        ),
        AssetModule(
            kind=AssetKind.CONNECTOR,
            table_name="connector_configs",
            display_name="Connector",
            display_plural="Connectors",
            icon="plug-connected",
            is_project_scoped=True,
            route_template="/admin/connectors?project_id={project_id}&connector={asset_id}",
            model_loader=_load_connector,
            name_column="display_name",
            gallery_visible=False,
        ),
        AssetModule(
            kind=AssetKind.DATATABLE,
            table_name="data_tables",
            display_name="Data Table",
            display_plural="Data Tables",
            icon="table-cells",
            is_project_scoped=True,
            route_template="/projects/{project_id}/tables/{asset_id}",
            model_loader=_load_datatable,
            name_column="display_name",
            size_column="row_count",
            source_column="connector_config_id",
        ),
        AssetModule(
            kind=AssetKind.MODEL,
            table_name="model_assets",
            display_name="Model",
            display_plural="Models",
            icon="cpu-chip",
            is_project_scoped=True,
            route_template="/projects/{project_id}/models/{asset_id}",
            model_loader=_load_model,
            name_column="name",
            owner_column="created_by",
            creatable=True,
        ),
        AssetModule(
            kind=AssetKind.DOCUMENT,
            table_name="documents",
            display_name="Document",
            display_plural="Documents",
            icon="document-text",
            is_project_scoped=True,
            route_template="/projects/{project_id}/documents/{asset_id}",
            model_loader=_load_document,
            name_column="title",
            size_column="chunk_count",
            source_column="connector_config_id",
        ),
        AssetModule(
            kind=AssetKind.WEB_CORPUS,
            table_name="web_corpora",
            display_name="Web Corpus",
            display_plural="Web Corpora",
            icon="globe-alt",
            is_project_scoped=True,
            route_template="/projects/{project_id}/web-corpus/{asset_id}",
            model_loader=_load_web_corpus,
            name_column="name",
            gallery_visible=False,
        ),
        AssetModule(
            kind=AssetKind.FILE,
            table_name="files",
            display_name="File",
            display_plural="Files",
            icon="file",
            is_project_scoped=True,
            route_template="/projects/{project_id}/files/{asset_id}",
            model_loader=_load_file,
            name_column="name",
            size_column="size_bytes",
        ),
        AssetModule(
            kind=AssetKind.VIDEO,
            table_name="videos",
            display_name="Video",
            display_plural="Videos",
            icon="video",
            is_project_scoped=True,
            route_template="/projects/{project_id}/videos/{asset_id}",
            model_loader=_load_video,
            name_column="name",
            size_column="size_bytes",
            source_column="source_file_id",
        ),
        AssetModule(
            kind=AssetKind.TABULAR_ONTOLOGY_MAPPING,
            table_name="tabular_ontology_mappings",
            display_name="Tabular Ontology Mapping",
            display_plural="Tabular Ontology Mappings",
            icon="schema",
            is_project_scoped=True,
            route_template="/admin/pipelines?project_id={project_id}&ontology_mapping={asset_id}",
            model_loader=_load_tabular_ontology_mapping,
            name_column="name",
            gallery_visible=False,
        ),
        AssetModule(
            kind=AssetKind.NETWORK_GRAPH_PROJECTION,
            table_name="network_graph_projections",
            display_name="Network Graph Projection",
            display_plural="Network Graph Projections",
            icon="network",
            is_project_scoped=True,
            route_template="/projects/{project_id}/network?projection={asset_id}",
            model_loader=_load_network_graph_projection,
            name_column="graph_signature",
            gallery_visible=False,
        ),
        DOCUMENT_WORKSPACE_MODULE,
        VIDEO_WORKSPACE_MODULE,
        AssetModule(
            kind=AssetKind.NETWORK_MAPPING,
            table_name="network_mappings",
            display_name="Network Mapping",
            display_plural="Network Mappings",
            icon="link",
            is_project_scoped=True,
            route_template="/projects/{project_id}/network?source=mapping&id={asset_id}",
            model_loader=_load_network_mapping,
            name_column="display_name",
        ),
        AssetModule(
            kind=AssetKind.CONVERSATION,
            table_name="conversations",
            display_name="Conversation",
            display_plural="Conversations",
            icon="chat-bubble",
            is_project_scoped=True,
            route_template="/projects/{project_id}/research?conversation={asset_id}",
            model_loader=_load_conversation,
            name_column="title",
            gallery_visible=False,
        ),
        AssetModule(
            kind=AssetKind.ONTOLOGY_OPERATION,
            table_name="ontology_operation_runs",
            display_name="Ontology Operation",
            display_plural="Ontology Operations",
            icon="bolt",
            is_project_scoped=True,
            route_template="/admin/ontology-studio?project_id={project_id}&operation={asset_id}",
            model_loader=_load_ontology_operation_run,
            gallery_visible=False,
        ),
        NETWORK_WORKSPACE_MODULE,
        ONTOLOGY_WORKSPACE_MODULE,
        MODEL_STUDIO_MODULE,
        SPREADSHEET_WORKSPACE_MODULE,
        APP_WORKSPACE_MODULE,
        PUBLISHED_DATASET_MODULE,
        TRANSFORM_MODULE,
        WORKFLOW_AUTOMATION_MODULE,
    )


def _ensure_loaded() -> None:
    global _ENTRIES, _BY_KIND, _BY_TABLE
    if _ENTRIES is not None:
        return
    entries = _build_entries()
    _ENTRIES = entries
    _BY_KIND = {entry.kind: entry for entry in entries}
    _BY_TABLE = {entry.table_name: entry for entry in entries}


def all_kinds() -> tuple[AssetModule, ...]:
    """Return every registered :class:`AssetModule` in declaration order."""
    _ensure_loaded()
    assert _ENTRIES is not None
    return _ENTRIES


def gallery_visible_kinds() -> tuple[AssetModule, ...]:
    """Return only the kinds users see in workspace listings + facets.

    ``gallery_visible=False`` kinds (today: ``CONVERSATION``) are
    registered for ``model_for`` lookups but aren't user assets and
    may not even carry the columns the unioned listing/facet queries
    assume (e.g. ``archived_at``). Every consumer that builds a
    project-wide UNION across asset tables must filter through this
    helper rather than iterating ``all_kinds()`` directly.
    """
    return tuple(info for info in all_kinds() if info.gallery_visible)


def get_kind(kind: AssetKind | str) -> AssetModule:
    """Look up the module for an asset kind.

    Accepts either an :class:`AssetKind` value or its string form so
    callers decoding API payloads can pass the raw string without first
    converting.
    """
    _ensure_loaded()
    assert _BY_KIND is not None
    if isinstance(kind, str) and not isinstance(kind, AssetKind):
        kind = AssetKind(kind)
    return _BY_KIND[kind]


def model_for(kind: AssetKind | str) -> "type[SQLModel]":
    """Return the SQLModel class for the given kind, loading it on demand."""
    return get_kind(kind).model_loader()


def resolve_table_to_kind(table_name: str) -> AssetModule | None:
    """Reverse-lookup: given a Postgres table name, return its module.

    Returns ``None`` for tables that are not registered asset kinds
    (association tables, audit log, system settings, etc.).
    """
    _ensure_loaded()
    assert _BY_TABLE is not None
    return _BY_TABLE.get(table_name)


def resolve_asset_project(
    session: "Session", kind: "AssetKind | str", asset_id: "uuid.UUID"
) -> "uuid.UUID | None":
    """Project owning an asset, or ``None`` for kinds that are not
    project-scoped.

    Generic over the registry rather than a per-kind switch, so a newly
    registered asset kind is reachable by anything that needs to authorize
    against an asset's project without editing this function.

    Raises ``LookupError`` when the asset does not exist, which callers map to
    a 404 -- deliberately the same answer they give for an asset in a project
    the caller cannot see, so the two are indistinguishable from outside.
    """
    module = get_kind(kind)
    model = module.model_loader()
    row = session.get(model, asset_id)
    if row is None:
        raise LookupError(f"No {module.kind.value} with id {asset_id}")
    if not module.is_project_scoped:
        return None
    return getattr(row, "project_id", None)
