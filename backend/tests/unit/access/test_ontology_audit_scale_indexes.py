from sqlalchemy import Index
from sqlmodel import SQLModel

from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_geo_positions import EntityGeoPosition
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.site_models import SpatialFrameTransform
from backend.models.tables.tabular_ontology import EntityTabularContribution


def _index_columns(model: type[SQLModel], index_name: str) -> tuple[str, ...]:
    for index in model.__table__.indexes:
        if index.name == index_name:
            assert isinstance(index, Index)
            return tuple(column.name for column in index.columns)
    raise AssertionError(f"{model.__name__} is missing index {index_name}")


def _postgresql_include(model: type[SQLModel], index_name: str) -> tuple[str, ...]:
    for index in model.__table__.indexes:
        if index.name == index_name:
            include = index.dialect_options["postgresql"].get("include") or []
            return tuple(include)
    raise AssertionError(f"{model.__name__} is missing index {index_name}")


def _index_expressions(model: type[SQLModel], index_name: str) -> tuple[str, ...]:
    for index in model.__table__.indexes:
        if index.name == index_name:
            return tuple(
                getattr(expression, "name", None) or str(expression)
                for expression in index.expressions
            )
    raise AssertionError(f"{model.__name__} is missing index {index_name}")


def _postgresql_where(model: type[SQLModel], index_name: str) -> str:
    for index in model.__table__.indexes:
        if index.name == index_name:
            where = index.dialect_options["postgresql"].get("where")
            return str(where)
    raise AssertionError(f"{model.__name__} is missing index {index_name}")


def _index_options(model: type[SQLModel], index_name: str) -> dict:
    for index in model.__table__.indexes:
        if index.name == index_name:
            return dict(index.dialect_options["postgresql"])
    raise AssertionError(f"{model.__name__} is missing index {index_name}")


def _index_names(model: type[SQLModel]) -> set[str]:
    return {str(index.name) for index in model.__table__.indexes}


def test_large_ontology_audit_indexes_match_hot_path_filters() -> None:
    # Both Main arms of the entity-type facet read it index-only (0610), and the
    # record access tuple keeps governed counts index-only too (0690b).
    assert _index_columns(Entity, "ix_entities_active_branch_type") == (
        "project_id",
        "project_branch_id",
        "entity_type",
    )
    assert _postgresql_include(Entity, "ix_entities_active_branch_type") == (
        "tenant_id",
        "valid_from",
        "updated_at",
        "id",
        "access_tuple_id",
    )
    assert _postgresql_where(Entity, "ix_entities_active_branch_type") == ("archived_at IS NULL")
    assert "ix_entities_project_tenant_active_type" not in _index_names(Entity)
    assert _index_columns(Entity, "ix_entities_project_tenant_source_asset") == (
        "project_id",
        "tenant_id",
        "source_asset_kind",
        "source_asset_id",
        "id",
    )
    assert _postgresql_where(Entity, "ix_entities_project_tenant_source_asset") == (
        "archived_at IS NULL"
    )
    # ix_entities_project_tenant_source_identity is deliberately GONE (0467):
    # zero lifetime production scans — ix_entities_project_tenant_source_scope
    # answers every query it was shaped for. Pin the absence so it is not
    # reintroduced by reflex.
    assert "ix_entities_project_tenant_source_identity" not in _index_names(Entity)
    assert _index_columns(Entity, "ix_entities_project_tenant_source_scope") == (
        "project_id",
        "tenant_id",
        "entity_type",
        "source_asset_id",
        "source_mapping_id",
    )
    assert _postgresql_where(Entity, "ix_entities_project_tenant_source_scope") == (
        "archived_at IS NULL"
    )
    assert _postgresql_include(Entity, "ix_entities_project_tenant_source_scope") == (
        "source_identity_key",
    )
    assert _index_columns(Entity, "ix_entities_archived_source_identity") == (
        "project_id",
        "tenant_id",
        "project_branch_id",
        "entity_type",
        "source_asset_id",
        "source_mapping_id",
        "source_identity_key",
    )
    assert _postgresql_where(Entity, "ix_entities_archived_source_identity") == (
        "archived_at IS NOT NULL AND source_identity_key IS NOT NULL"
    )
    assert _index_columns(
        SpatialFrameTransform, "ix_spatial_frame_transform_source_claim_lookup"
    ) == (
        "site_model_id",
        "write_scope",
        "observed_at",
        "project_branch_id",
    )
    assert (
        _postgresql_where(SpatialFrameTransform, "ix_spatial_frame_transform_source_claim_lookup")
        == "source_locator IS NOT NULL AND observed_at IS NOT NULL"
    )
    # ix_entity_relationships_project_tenant is deliberately GONE (0617): a key
    # prefix of the updated-at index below, which serves project-scoped
    # counts, audits and the projects FK cascade with the same plan.
    assert "ix_entity_relationships_project_tenant" not in _index_names(EntityRelationship)
    assert _index_columns(
        EntityRelationship,
        "ix_entity_relationships_project_tenant_updated",
    ) == ("project_id", "tenant_id", "updated_at")
    # ix_entity_tabular_contrib_project_tenant is deliberately GONE (0498): an
    # exact-key duplicate of the audit cover index below, which has the same
    # keys plus an INCLUDE payload and answers everything it answered.
    assert "ix_entity_tabular_contrib_project_tenant" not in _index_names(EntityTabularContribution)
    assert _index_columns(
        EntityTabularContribution,
        "ix_entity_tabular_contrib_project_tenant_audit_cover",
    ) == ("project_id", "tenant_id")
    assert _postgresql_include(
        EntityTabularContribution,
        "ix_entity_tabular_contrib_project_tenant_audit_cover",
    ) == ("entity_id", "relationship_id", "error", "project_branch_id", "updated_at", "id")
    assert _index_columns(
        AssetEdge,
        "ix_asset_edges_tenant_produces_lineage_cover",
    ) == (
        "tenant_id",
        "upstream_id",
        "downstream_id",
    )
    assert (
        _postgresql_include(
            AssetEdge,
            "ix_asset_edges_tenant_produces_lineage_cover",
        )
        == ()
    )
    assert _postgresql_where(
        AssetEdge,
        "ix_asset_edges_tenant_produces_lineage_cover",
    ) == ("upstream_kind = 'datatable' AND downstream_kind = 'entity' AND edge_type = 'produces'")


def test_entities_model_does_not_reintroduce_redundant_single_column_indexes() -> None:
    assert not {
        "ix_entities_archived_at",
        "ix_entities_entity_type",
        "ix_entities_project_id",
        "ix_entities_tenant_id",
    } & _index_names(Entity)


def test_network_projection_freshness_indexes_match_signature_tokens() -> None:
    assert _index_columns(Entity, "ix_entities_project_tenant_active_updated") == (
        "project_id",
        "tenant_id",
        "updated_at",
    )
    assert _postgresql_where(Entity, "ix_entities_project_tenant_active_updated") == (
        "archived_at IS NULL"
    )
    assert _index_columns(Entity, "ix_entities_project_tenant_id_integrity_cover") == (
        "project_id",
        "tenant_id",
        "id",
    )
    assert _postgresql_include(
        Entity,
        "ix_entities_project_tenant_id_integrity_cover",
    ) == ("archived_at", "entity_type")
    assert _index_expressions(Entity, "ix_entities_active_type_normalized_name") == (
        "project_id",
        "tenant_id",
        "entity_type",
        "(nullif(lower(regexp_replace(trim(canonical_name), '\\s+', ' ', 'g')), ''))",
    )
    assert _postgresql_where(Entity, "ix_entities_active_type_normalized_name") == (
        "archived_at IS NULL"
    )
    assert _postgresql_include(Entity, "ix_entities_active_type_normalized_name") == (
        "id",
        "canonical_name",
        "source_asset_kind",
        "source_asset_id",
    )
    assert _index_expressions(Entity, "ix_entities_document_duplicate_blocks") == (
        "project_id",
        "tenant_id",
        "source_asset_id",
        "write_scope",
        "entity_type",
        "(lower(trim(canonical_name)))",
    )
    assert _postgresql_where(Entity, "ix_entities_document_duplicate_blocks") == (
        "archived_at IS NULL "
        "AND source_asset_kind = 'document' "
        "AND source_asset_id IS NOT NULL "
        "AND write_scope IS NOT NULL"
    )
    assert _postgresql_include(Entity, "ix_entities_document_duplicate_blocks") == (
        "id",
        "created_at",
    )
    # ix_entities_active_non_document_authority is deliberately GONE (0467):
    # zero lifetime production scans — the planner always answers from
    # a (project_id, tenant_id, entity_type) index plus a row filter.
    assert "ix_entities_active_non_document_authority" not in _index_names(Entity)
    assert _index_columns(
        EntityRelationship,
        "ix_entity_relationships_project_tenant_updated",
    ) == ("project_id", "tenant_id", "updated_at")
    assert _index_columns(
        EntityRelationship,
        "ix_entity_relationships_project_tenant_audit_cover",
    ) == ("project_id", "tenant_id")
    assert _postgresql_include(
        EntityRelationship,
        "ix_entity_relationships_project_tenant_audit_cover",
    ) == ("source_locator", "projector_id")
    assert _index_columns(
        EntityRelationship,
        "ix_entity_relationships_project_tenant_endpoints_type",
    ) == (
        "project_id",
        "tenant_id",
        "from_entity_id",
        "to_entity_id",
        "relationship_type",
    )
    assert _index_columns(EntityRelationship, "ix_entity_relationships_project_tenant_id") == (
        "project_id",
        "tenant_id",
        "id",
    )
    # ix_ontology_relationship_contrib_project_updated is deliberately GONE
    # (0543): it was built for the network graph signature counter but omitted
    # ``tenant_id``, so the counter's tenant predicate still needed the heap.
    # ix_orc_graph_signature_freshness carries the counter's full scope and
    # answers it index-only.
    assert "ix_ontology_relationship_contrib_project_updated" not in _index_names(
        OntologyRelationshipContribution
    )
    assert _index_columns(
        OntologyRelationshipContribution,
        "ix_orc_graph_signature_freshness",
    ) == ("project_id", "tenant_id", "updated_at")
    assert _index_columns(
        OntologyRelationshipContribution,
        "ix_rel_contrib_status_rel_endpoints",
    ) == ("project_id", "tenant_id", "status", "relationship_id")
    assert _postgresql_include(
        OntologyRelationshipContribution,
        "ix_rel_contrib_status_rel_endpoints",
    ) == (
        "evidence_locator",
        "source_locator",
        "polarity",
        "projector_id",
        "from_entity_id",
        "to_entity_id",
    )
    assert _index_columns(
        OntologyRelationshipContribution,
        "ix_rel_contrib_active_bound_endpoints",
    ) == ("project_id", "tenant_id", "relationship_id")
    assert _postgresql_include(
        OntologyRelationshipContribution,
        "ix_rel_contrib_active_bound_endpoints",
    ) == ("from_entity_id", "to_entity_id")
    assert (
        _postgresql_where(
            OntologyRelationshipContribution,
            "ix_rel_contrib_active_bound_endpoints",
        )
        == "status = 'active' AND relationship_id IS NOT NULL"
    )
    assert _index_columns(
        OntologyRelationshipContribution,
        "ix_rel_contrib_active_unbound_integrity",
    ) == ("project_id", "tenant_id")
    assert (
        _postgresql_where(
            OntologyRelationshipContribution,
            "ix_rel_contrib_active_unbound_integrity",
        )
        == "status = 'active' AND relationship_id IS NULL"
    )
    assert _index_columns(
        EntityIdentifierClaim,
        "ix_entity_identifier_claims_project_revoked_updated",
    ) == ("project_id", "revoked_at", "updated_at")
    assert _index_columns(
        EntityIdentifierClaim,
        "ix_id_claims_active_type_ns_entity_located",
    ) == (
        "project_id",
        "tenant_id",
        "entity_type_name",
        "namespace_name",
        "entity_id",
    )
    assert _index_expressions(
        EntityIdentifierClaim,
        "ix_id_claims_active_type_ns_entity_located",
    )[-1] == (
        "(source_locator IS NOT NULL "
        "AND source_locator != '{}'::jsonb "
        "AND source_locator != 'null'::jsonb)"
    )
    assert (
        _postgresql_where(
            EntityIdentifierClaim,
            "ix_id_claims_active_type_ns_entity_located",
        )
        == "revoked_at IS NULL AND entity_id IS NOT NULL"
    )
    assert (
        _postgresql_include(
            EntityIdentifierClaim,
            "ix_id_claims_active_type_ns_entity_located",
        )
        == ()
    )
    assert _index_columns(
        EntityIdentifierClaim,
        "ix_id_claims_active_contribution_audit",
    ) == ("project_id", "tenant_id", "ontology_entity_contribution_id")
    assert (
        _postgresql_where(
            EntityIdentifierClaim,
            "ix_id_claims_active_contribution_audit",
        )
        == "revoked_at IS NULL AND ontology_entity_contribution_id IS NOT NULL"
    )
    assert _index_columns(
        EntityResolutionDecision,
        "ix_entity_resolution_decision_protected_reject_pair",
    ) == ("project_id", "tenant_id", "entity_type_name", "pair_key")
    assert (
        _postgresql_where(
            EntityResolutionDecision,
            "ix_entity_resolution_decision_protected_reject_pair",
        )
        == "status = 'rejected' AND protected IS TRUE"
    )
    assert _index_columns(
        EntityIdentifierClaim,
        "ix_id_claims_missing_locator_entity",
    ) == (
        "project_id",
        "tenant_id",
        "entity_id",
        "source_asset_kind",
        "source_asset_id",
        "entity_type_name",
        "namespace_name",
    )
    assert (
        _postgresql_where(
            EntityIdentifierClaim,
            "ix_id_claims_missing_locator_entity",
        )
        == "revoked_at IS NULL "
        "AND (source_locator IS NULL "
        "OR source_locator = '{}'::jsonb "
        "OR source_locator = 'null'::jsonb)"
    )
    assert _index_expressions(
        OntologyEntityContribution,
        "ix_oec_document_projected_entity_audit",
    ) == (
        "project_id",
        "tenant_id",
        "canonical_entity_id",
        "entity_type",
        "(lower(trim(entity_name)))",
        "source_asset_id",
    )
    assert (
        _postgresql_where(
            OntologyEntityContribution,
            "ix_oec_document_projected_entity_audit",
        )
        == "source_asset_kind = 'document' "
        "AND status = 'projected' "
        "AND canonical_entity_id IS NOT NULL"
    )
    assert _postgresql_include(
        OntologyEntityContribution,
        "ix_oec_document_projected_entity_audit",
    ) == ("id",)


def test_geographic_placement_indexes_match_the_geo_signature_and_read_paths() -> None:
    """The geographic space adds its own freshness token and its own hot reads.

    ``network_geo_placement_signature`` aggregates ``entity_geo_positions``
    and ``entity_type_definitions`` by (project, tenant, branch) on every map
    read, the node-first window probes placed rows by lon/lat bounding box,
    and the placement report groups by status. Each of those has an index
    here, and pinning them keeps a later index rename from turning a
    per-request aggregate into a sequential scan on a project with a million
    placements.
    """

    assert _index_columns(EntityGeoPosition, "uq_entity_geo_positions_entity_branch") == (
        "entity_id",
        "project_branch_id",
    )
    assert (
        _index_options(EntityGeoPosition, "uq_entity_geo_positions_entity_branch").get(
            "nulls_not_distinct"
        )
        is True
    ), "Main and a branch row must be able to coexist for one entity"

    # The region-select candidate probe. Keyed on the ENVELOPE ordinates, not
    # the representative point: the region predicate is an envelope OVERLAP, so
    # `min_lat`/`max_lat`/`min_lon`/`max_lon` are the columns the query names
    # and `(lat, lon)` indexed a pair nothing referenced. `project_branch_id`
    # is a key column rather than an INCLUDE because the branch overlay is a
    # searchable predicate. Partial, because in a half-mapped project the
    # unplaced rows are the majority and never satisfy a spatial predicate.
    assert _index_columns(EntityGeoPosition, "ix_entity_geo_positions_bbox") == (
        "project_id",
        "tenant_id",
        "min_lat",
        "max_lat",
        "min_lon",
        "max_lon",
        "project_branch_id",
    )
    assert (
        _postgresql_where(EntityGeoPosition, "ix_entity_geo_positions_bbox")
        == "placement_status = 'placed'"
    )

    # The placement report and the geo freshness aggregate share this one:
    # both lead with (project_id, tenant_id). `updated_at` and
    # `project_branch_id` are INCLUDEd so `network_geo_placement_signature`'s
    # `count(*)` + `max(updated_at)` -- which runs once per pan and per zoom of
    # every geographic pane -- is an INDEX-ONLY scan. Without them every row in
    # the range needs a heap fetch to read a timestamp, which on a
    # million-placement project is a million random reads per map request.
    assert _index_columns(EntityGeoPosition, "ix_entity_geo_positions_report") == (
        "project_id",
        "tenant_id",
        "placement_status",
    )
    assert _postgresql_include(EntityGeoPosition, "ix_entity_geo_positions_report") == (
        "entity_id",
        "placement_reason",
        "project_branch_id",
        "updated_at",
    )
