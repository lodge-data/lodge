"""Concrete @asset registrations for Lodge pipelines.

Importing this package triggers every submodule's @asset decorator,
so the asset registry is populated. The app + worker startup paths
import this module so the dispatcher and any future scheduler
sees real assets.

The registered assets are:

- ``document.chunks`` — per-document, dynamic-partitioned.
- ``document.vectors`` — deps={"document.chunks"}.
- ``entities`` — deps={"document.chunks"}, convergent-merge
  semantic.
- ``datatable`` + ``schema_snapshot`` — per-DataTable, with the
  ``datatables`` partition dimension.
- ``network_mapping`` — per-NetworkMapping freshness validation
  + materialization-stream emission; uses the ``network_mappings``
  partition dimension.

Tabular ontology mappings add a governed per-mapping
materialization asset driven by DataTable refreshes.
"""

from backend.modules.asset_graph.assets import (
    datatable,  # noqa: F401
    document_chunks,  # noqa: F401
    document_vectors,  # noqa: F401
    entities,  # noqa: F401
    entity_brief_refresh,  # noqa: F401
    network_graph_binary_artifact,  # noqa: F401
    network_graph_projection,  # noqa: F401
    network_mapping,  # noqa: F401
    tabular_agent_entities,  # noqa: F401
    tabular_ontology,  # noqa: F401
)
from backend.modules.asset_graph.core.registry import all_assets


def ensure_asset_registrations() -> None:
    """Re-register concrete assets if a test cleared the registry."""
    existing = {defn.key for defn in all_assets()}
    if "document.chunks" not in existing:
        document_chunks.register_document_chunks_asset()
    if "document.vectors" not in existing:
        document_vectors.register_document_vectors_asset()
    if "entities" not in existing:
        entities.register_entities_asset()
    if "entity_brief_refresh" not in existing:
        entity_brief_refresh.register_entity_brief_refresh_asset()
    if "datatable" not in existing:
        datatable.register_datatable_asset()
    if "schema_snapshot" not in {defn.key for defn in all_assets()}:
        datatable.register_schema_snapshot_asset()
    if "network_mapping" not in {defn.key for defn in all_assets()}:
        network_mapping.register_network_mapping_asset()
    if "network_graph_projection" not in {defn.key for defn in all_assets()}:
        network_graph_projection.register_network_graph_projection_asset()
    if "network_graph_binary_artifact" not in {defn.key for defn in all_assets()}:
        network_graph_binary_artifact.register_network_graph_binary_artifact_asset()
    if "tabular_ontology" not in {defn.key for defn in all_assets()}:
        tabular_ontology.register_tabular_ontology_asset()
    if "tabular_agent_entities" not in {defn.key for defn in all_assets()}:
        tabular_agent_entities.register_tabular_agent_entities_asset()


ensure_asset_registrations()

__all__ = ["ensure_asset_registrations"]
