"""Every column that names an entity, and what a merge does to it.

A merge is a revision membership: the merged-away row stays and the active
revision maps it to its survivor. Nothing is rewritten, so a fact attached to
the merged-away row survives only if whoever reads the survivor also reads its
members. This registry is the list of those facts. The contract test
``tests/contracts/ontology/test_entity_fact_registry_contract.py`` derives the
columns from the migrated schema (every foreign key to ``entities.id``, every
uuid column named for an entity, every polymorphic ``*_kind``/``*_id`` pair)
and fails when one is not declared here, or when a read-through entry does
not name an importable reader.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class FactBehaviour(StrEnum):
    """What a merge does to a fact attached to the merged-away entity."""

    #: The fact stays on the member. ``reader`` follows membership so the
    #: survivor shows it, under the fold rule (a member's facts reach a
    #: survivor only when the member has no record requirement or exactly
    #: the survivor's).
    READ_THROUGH = "read_through"
    #: Activation copies the fact onto the survivor (``reader`` names the
    #: handler). The member keeps its own copy so a split restores it.
    FOLD_AT_APPLY = "fold_at_apply"
    #: The column records the resolution itself: decisions, candidates,
    #: memberships, merge history. It names exactly the ids it was about.
    IDENTITY = "identity"
    #: A cache or projection rebuilt from other facts. The rebuild reads
    #: through membership; the stale row is never the source of truth.
    DERIVED = "derived"
    #: A record of something that happened, naming the id it happened to:
    #: events, notifications, run logs, branch change ledgers. Rewriting it
    #: would falsify history.
    HISTORICAL = "historical"
    #: A grant of access to that record (a permission, share link, embed
    #: token, guest link). It stays on the member and never reaches the
    #: survivor: the survivor carries facts from other records, so carrying
    #: the grant would widen what its holder can read.
    STAYS_ON_MEMBER = "stays_on_member"
    #: A polymorphic reference whose kind never names an entity.
    NOT_AN_ENTITY = "not_an_entity"


@dataclass(frozen=True)
class EntityFact:
    table: str
    column: str
    behaviour: FactBehaviour
    #: Dotted path of the function that carries the behaviour out, for
    #: READ_THROUGH and FOLD_AT_APPLY. Empty means the reader is missing.
    reader: str = ""
    note: str = ""


_R = FactBehaviour.READ_THROUGH
_F = FactBehaviour.FOLD_AT_APPLY
_I = FactBehaviour.IDENTITY
_D = FactBehaviour.DERIVED
_H = FactBehaviour.HISTORICAL
_N = FactBehaviour.NOT_AN_ENTITY
_S = FactBehaviour.STAYS_ON_MEMBER

_PROPERTY_VALUES = "backend.modules.permissions.data_access.property_values.readable_values"
_RELATIONSHIP_ENDPOINTS = (
    "backend.modules.ontology.read_models.revision_entity_lookup."
    "canonical_endpoint_ids_for_relationship"
)
_SOURCE_OWNERS = "backend.modules.ontology.timeseries.resolution_sources.source_owners"
_COMPONENT_IDS = "backend.modules.ontology.read_model_components.active_component_entity_ids"
_UPSTREAM_OF = "backend.modules.lineage.service.traversal.upstream_of"
_PROPOSALS = "backend.modules.ontology.graph_facts.crud.list_graph_fact_proposals"
_SURVIVORS = "backend.modules.ontology.entity_survivors.survivor_ids"
_OBJECT_STATE = "backend.modules.ontology.operations.merged_object_state.effective_state_rows"
_RUN_FAMILY = "backend.modules.ontology.entity_survivors.answering_ids_by_entity"
_SPATIAL = "backend.modules.ontology.spatial.merged_identities."
_SPATIAL_FOLD = _SPATIAL + "spatial_identity_fold"

ENTITY_FACT_TABLES: tuple[EntityFact, ...] = (
    # Kind columns that never name an entity, or name one only for access.
    EntityFact("access_key_authorities", "holder_kind", _N, note="key administrators"),
    EntityFact("access_principal_grants", "source_kind", _N, note="how a grant was derived"),
    EntityFact(
        "access_requirement_contributions", "source_kind", _N, note="rule, folder, or lineage"
    ),
    EntityFact(
        "access_requirement_contributions",
        "target_kind",
        _S,
        note="a requirement on a duplicate never moves onto its survivor",
    ),
    EntityFact("asset_shortcuts", "target_kind", _N, note="Library items; entities are not placed"),
    EntityFact("datatable_read_cursors", "consumer_kind", _N, note="mappings and transforms"),
    # Foreign keys to entities.id.
    EntityFact("entity_brief_snapshots", "entity_id", _D, note="brief cache"),
    EntityFact("entity_document_contributions", "entity_id", _R, _SOURCE_OWNERS),
    EntityFact("entity_embeddings", "entity_id", _D, note="search vectors"),
    EntityFact(
        "entity_geo_positions",
        "entity_id",
        _D,
        note="placement sidecar of properties, resynced when the fold changes them",
    ),
    EntityFact(
        "entity_graph_revision_elections",
        "survivor_entity_id",
        _I,
        note="the recorded survivor of a cluster; a merge records its own election",
    ),
    EntityFact("entity_graph_revision_memberships", "canonical_entity_id", _I),
    EntityFact("entity_identifier_claims", "entity_id", _R, _SURVIVORS),
    EntityFact("entity_merge_history", "keeper_entity_id", _I),
    EntityFact(
        "entity_profiles",
        "entity_id",
        _F,
        "backend.modules.ontology.resolution.decision_activation._fold_profile_edits",
        note="a split removes the copy again (lodge_unfold_entity_profile_edits)",
    ),
    EntityFact("entity_relationships", "from_entity_id", _R, _RELATIONSHIP_ENDPOINTS),
    EntityFact("entity_relationships", "to_entity_id", _R, _RELATIONSHIP_ENDPOINTS),
    EntityFact("entity_resolution_candidates", "candidate_entity_id", _I),
    EntityFact("entity_resolution_candidates", "source_entity_id", _I),
    EntityFact("entity_resolution_decisions", "candidate_entity_id", _I),
    EntityFact("entity_resolution_decisions", "source_entity_id", _I),
    EntityFact("entity_resolution_decisions", "winner_entity_id", _I),
    EntityFact("entity_restricted_properties", "entity_id", _R, _PROPERTY_VALUES),
    EntityFact("entity_search_terms", "entity_id", _D, note="search index"),
    EntityFact("entity_tabular_contributions", "entity_id", _R, _SOURCE_OWNERS),
    EntityFact("entity_timeseries_cache", "entity_id", _D, note="series cache"),
    EntityFact("entity_timeseries_cache_generations", "entity_id", _D, note="series cache"),
    EntityFact("entity_timeseries_observations", "entity_id", _R, _SOURCE_OWNERS),
    EntityFact("entity_timeseries_property_refs", "entity_id", _R, _SOURCE_OWNERS),
    EntityFact("entity_timeseries_source_cache", "entity_id", _D, note="series cache"),
    EntityFact("entity_timeseries_source_refs", "entity_id", _R, _SOURCE_OWNERS),
    EntityFact("geofence_occupancies", "entity_id", _D, note="reconciled from live placements"),
    EntityFact(
        "geofence_occupancies",
        "geofence_entity_id",
        _D,
        note="reconciled from live placements",
    ),
    EntityFact(
        "geographic_workspace_entities",
        "entity_id",
        _H,
        note="no code reads or writes it since migration 0184",
    ),
    EntityFact(
        "network_workspace_entities",
        "entity_id",
        _R,
        "backend.api.network.workspaces.list_pinned_entities",
    ),
    EntityFact("ontology_entity_contributions", "canonical_entity_id", _R, _SOURCE_OWNERS),
    EntityFact("ontology_graph_fact_proposals", "from_entity_id", _R, _PROPOSALS),
    EntityFact("ontology_graph_fact_proposals", "target_entity_id", _R, _PROPOSALS),
    EntityFact("ontology_graph_fact_proposals", "to_entity_id", _R, _PROPOSALS),
    EntityFact("ontology_object_state_transitions", "entity_id", _R, _RUN_FAMILY),
    EntityFact("ontology_object_states", "entity_id", _R, _OBJECT_STATE),
    EntityFact("ontology_operation_runs", "target_entity_id", _R, _RUN_FAMILY),
    EntityFact("ontology_property_provenance", "entity_id", _R, _COMPONENT_IDS),
    EntityFact("ontology_property_values", "entity_id", _D, note="typed property index"),
    EntityFact("operational_rule_firings", "entity_id", _H, note="rule firing log"),
    EntityFact("source_writebacks", "entity_id", _H, note="source write-back ledger"),
    EntityFact("principal_record_links", "entity_id", _S, note="guest record grant"),
    EntityFact("site_model_entity_geometries", "entity_id", _R, _SPATIAL + "present_geometries"),
    EntityFact("site_model_versions", "facility_entity_id", _R, _SPATIAL + "present_site_models"),
    EntityFact(
        "spatial_frame_transforms", "child_entity_id", _R, _SPATIAL + "present_frame_claims"
    ),
    EntityFact(
        "spatial_frame_transforms", "parent_entity_id", _R, _SPATIAL + "present_frame_claims"
    ),
    # Entity ids stored without a foreign key.
    EntityFact("access_personas", "entity_ids", _S, note="view-as subject's record links"),
    EntityFact("access_principal_links", "entity_id", _S, note="guest identity link"),
    EntityFact("access_view_sessions", "entity_ids", _H, note="view-as audit record"),
    EntityFact(
        "computed_value_inputs",
        "entity_id",
        _R,
        "backend.modules.ontology.computed_values.status.answering_inputs",
        note="a run's inputs compare against the merge survivor",
    ),
    EntityFact("entity_graph_effective_memberships", "canonical_entity_id", _I),
    EntityFact("entity_graph_effective_memberships", "member_entity_id", _I),
    EntityFact("entity_graph_revision_memberships", "member_entity_id", _I),
    EntityFact("entity_merge_history", "retired_entity_id", _I),
    EntityFact("entity_resolution_decisions", "retired_entity_id", _I),
    EntityFact(
        "entity_tombstones",
        "entity_id",
        _I,
        note="why a hard-deleted entity row ended; a merge never touches it",
    ),
    EntityFact("geo_space_time_search_runs", "candidate_entity_ids", _H, note="search results"),
    EntityFact("network_graph_projection_edges", "from_entity_id", _D, note="graph projection"),
    EntityFact("network_graph_projection_edges", "to_entity_id", _D, note="graph projection"),
    EntityFact("network_graph_projection_nodes", "entity_id", _D, note="graph projection"),
    EntityFact(
        "ontology_operation_runs",
        "target_entity_ids",
        _H,
        note="what the run was asked to touch; readers key on target_entity_id",
    ),
    EntityFact(
        "ontology_relationship_contributions", "from_entity_id", _R, _RELATIONSHIP_ENDPOINTS
    ),
    EntityFact("ontology_relationship_contributions", "to_entity_id", _R, _RELATIONSHIP_ENDPOINTS),
    EntityFact(
        "ontology_source_watchers",
        "target_entity_id",
        _H,
        note="refresh bookkeeping; a refresh re-resolves its source row",
    ),
    EntityFact(
        "geo_raster_overlays", "entity_id", _R, _SPATIAL_FOLD, note="map overlay's bound site"
    ),
    EntityFact("spatial_coverage_evidence", "frame_entity_id", _R, _SPATIAL_FOLD),
    EntityFact("spatial_coverage_evidence", "observer_entity_id", _R, _SPATIAL_FOLD),
    EntityFact("spatial_observation_evidence", "frame_entity_id", _R, _SPATIAL_FOLD),
    EntityFact("spatial_observation_evidence", "observer_entity_id", _R, _SPATIAL_FOLD),
    EntityFact("spatial_observation_evidence", "resolved_entity_id", _R, _SPATIAL_FOLD),
    EntityFact("tabular_materialization_run_entities", "entity_id", _H, note="run output log"),
    EntityFact(
        "tabular_materialization_run_relationship_observations",
        "source_entity_id",
        _H,
        note="run output log",
    ),
    EntityFact(
        "tabular_materialization_run_relationship_observations",
        "target_entity_id",
        _H,
        note="run output log",
    ),
    EntityFact(
        "tabular_ontology_property_index_runs", "cursor_entity_id", _H, note="index run cursor"
    ),
    EntityFact("tabular_property_index_work_entities", "entity_id", _D, note="index work queue"),
    EntityFact("tabular_relationship_bundles", "source_entity_id", _R, _RELATIONSHIP_ENDPOINTS),
    EntityFact("tabular_relationship_bundles", "target_entity_ids", _R, _RELATIONSHIP_ENDPOINTS),
    # Polymorphic references, keyed by the ``*_kind`` column of the pair.
    EntityFact("agent_project_assets", "asset_kind", _S, note="agent asset grant"),
    EntityFact("analysis_workspaces", "data_source_kind", _N, note="tables and datasets"),
    EntityFact("asset_avatars", "asset_kind", _R, "backend.modules.assets.avatars.load_avatar_map"),
    EntityFact(
        "asset_comments", "asset_kind", _R, "backend.modules.comments.service.list_asset_comments"
    ),
    EntityFact(
        "asset_custom_field_values",
        "asset_kind",
        _R,
        "backend.api.assets.custom_fields.get_field_bundle",
    ),
    EntityFact("asset_edge_corrections", "previous_downstream_kind", _H, note="lineage audit"),
    EntityFact("asset_edges", "downstream_kind", _R, _UPSTREAM_OF),
    EntityFact("asset_edges", "upstream_kind", _R, _UPSTREAM_OF),
    EntityFact("asset_embed_tokens", "asset_kind", _S, note="public embed grant"),
    EntityFact(
        "asset_glossary_terms",
        "asset_kind",
        _R,
        "backend.modules.glossary.assignments.terms_for_asset",
    ),
    EntityFact("asset_health", "asset_kind", _D, note="health rollup"),
    EntityFact("asset_materializations", "asset_kind", _H, note="materialization log"),
    EntityFact("asset_notes", "asset_kind", _R, "backend.api.notes._read_note"),
    EntityFact("asset_permissions", "asset_kind", _S, note="permission grant"),
    EntityFact("asset_provenance_operations", "asset_kind", _H, note="provenance log"),
    EntityFact("asset_share_links", "asset_kind", _S, note="share link grant"),
    EntityFact(
        "asset_tags", "asset_kind", _R, "backend.modules.assets.workspace_enrichment.load_tag_map"
    ),
    EntityFact("asset_unit_provenance", "asset_kind", _H, note="provenance log"),
    EntityFact("asset_unit_provenance", "source_asset_kind", _H, note="provenance log"),
    EntityFact("asset_versions", "asset_kind", _H, note="version history"),
    EntityFact("collab_documents", "asset_kind", _N, note="documents and workspaces"),
    EntityFact("conversation_workspace_tabs", "workspace_kind", _N, note="workspaces"),
    EntityFact("conversations", "seeded_workspace_kind", _N, note="workspaces"),
    EntityFact("data_quality_rules", "asset_kind", _N, note="tables and datasets"),
    EntityFact("domain_events", "asset_kind", _H, note="event log"),
    EntityFact("entities", "source_asset_kind", _N, note="the entity's own source"),
    EntityFact("entity_document_contributions", "source_asset_kind", _N, note="documents"),
    EntityFact("entity_identifier_claims", "source_asset_kind", _N, note="source assets"),
    EntityFact("entity_relationships", "source_asset_kind", _N, note="source assets"),
    EntityFact("entity_tabular_contributions", "source_asset_kind", _N, note="tables"),
    EntityFact(
        "managed_pipeline_writeback_effects", "artifact_kind", _N, note="pipeline artifacts"
    ),
    EntityFact(
        "managed_pipeline_writeback_effects",
        "target_kind",
        _N,
        note="delivery targets: notifications, alert channels, webhooks, connectors",
    ),
    EntityFact(
        "notification_subscriptions",
        "asset_kind",
        _R,
        "backend.modules.notifications.subscriptions.list_subscriptions_for_event",
    ),
    EntityFact("notifications", "asset_kind", _H, note="delivered notifications"),
    EntityFact(
        "ontology_entity_contributions",
        "source_asset_kind",
        _N,
        note="source assets; human_edit and operation rows name the edited entity, "
        "which canonical_entity_id also carries",
    ),
    EntityFact("ontology_graph_fact_proposals", "source_asset_kind", _N, note="source assets"),
    EntityFact("ontology_object_state_transitions", "actor_kind", _N, note="users and agents"),
    EntityFact("ontology_projection_policies", "source_asset_kind", _N, note="source assets"),
    EntityFact("ontology_projection_runs", "source_asset_kind", _N, note="source assets"),
    EntityFact("ontology_property_provenance", "source_kind", _N, note="source assets"),
    EntityFact("ontology_raw_observations", "source_asset_kind", _N, note="source assets"),
    EntityFact(
        "ontology_relationship_contributions", "source_asset_kind", _N, note="source assets"
    ),
    EntityFact("ontology_source_watchers", "source_asset_kind", _N, note="source assets"),
    EntityFact("operation_progress", "operation_kind", _N, note="background operations"),
    EntityFact("pipeline_run_outputs", "asset_kind", _H, note="run output log"),
    EntityFact("project_asset_pins", "asset_kind", _R, "backend.api.assets.pins.list_pins"),
    EntityFact("project_branch_changes", "resource_kind", _H, note="branch change ledger"),
    EntityFact("project_branch_commit_entries", "resource_kind", _H, note="branch commit ledger"),
    EntityFact("project_branch_foreign_targets", "target_kind", _H, note="branch merge ledger"),
    EntityFact("quality_runs", "asset_kind", _N, note="tables and datasets"),
    EntityFact("realtime_connections", "asset_kind", _N, note="live sessions on workspaces"),
    EntityFact("search_click_events", "clicked_kind", _H, note="search analytics"),
    EntityFact("spreadsheet_workspaces", "data_source_kind", _N, note="tables"),
    EntityFact("tenant_share_agreements", "asset_kind", _S, note="cross-tenant grant"),
    EntityFact("transforms", "output_asset_kind", _N, note="tables"),
    EntityFact(
        "user_asset_bookmarks",
        "asset_kind",
        _R,
        "backend.modules.bookmarks.service.list_user_bookmarks",
    ),
    EntityFact("workspace_snapshots", "workspace_kind", _N, note="workspaces"),
    EntityFact("workspace_thumbnails", "workspace_kind", _N, note="workspaces"),
)


__all__ = ["ENTITY_FACT_TABLES", "EntityFact", "FactBehaviour"]
