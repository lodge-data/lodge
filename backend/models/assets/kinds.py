"""Canonical asset kind discriminator shared across models and services."""

from __future__ import annotations

from enum import StrEnum


class AssetKind(StrEnum):
    """Canonical discriminator for every addressable asset type.

    The string values are the stable identifiers used in polymorphic
    columns, API payloads, and URLs. Never rename a value — add a new
    member and migrate.
    """

    ENTITY = "entity"
    RELATIONSHIP = "relationship"
    CONNECTOR = "connector"
    DATATABLE = "datatable"
    DOCUMENT = "document"
    WEB_CORPUS = "web_corpus"
    FILE = "file"
    VIDEO = "video"
    TABULAR_ONTOLOGY_MAPPING = "tabular_ontology_mapping"
    NETWORK_GRAPH_PROJECTION = "network_graph_projection"
    DOCUMENT_WORKSPACE = "document_workspace"
    VIDEO_WORKSPACE = "video_workspace"
    NETWORK_MAPPING = "network_mapping"
    NETWORK_WORKSPACE = "network_workspace"
    SPREADSHEET_WORKSPACE = "spreadsheet_workspace"
    ONTOLOGY_WORKSPACE = "ontology_workspace"
    APP_WORKSPACE = "app_workspace"
    PUBLISHED_DATASET = "published_dataset"
    TRANSFORM = "transform"
    WORKFLOW_AUTOMATION = "workflow_automation"
    # Conversations participate in lineage as sources of generated assets.
    # They are not workspaces and never surface in the launcher or gallery.
    CONVERSATION = "conversation"
    ONTOLOGY_OPERATION = "ontology_operation"
    MODEL = "model"
    # Virtual project singleton backing the tabbed Model Workspace. Model
    # assets remain separate ordinary assets; this kind points at the project
    # row so every conversation opens exactly one workspace per project.
    MODEL_STUDIO = "model_studio"
    ONTOLOGY_STUDIO = "ontology_studio"
