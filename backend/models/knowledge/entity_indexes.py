"""Index definitions for entity visibility, search, and resolution."""

from sqlalchemy import Index, text


def entity_indexes() -> tuple[Index, ...]:
    return (
        Index(
            "ix_entities_project_tenant_branch_visibility",
            "project_id",
            "tenant_id",
            "project_branch_id",
        ),
        # Entity-type counts and freshness, per Main arm (0610). Keyed by the
        # branch label so the base arm (IS NULL) and the member arm (IN the
        # merged branches) each read only their own rows, and covering what
        # the facet and workspace counts read, so neither visits the heap.
        # Replaced ix_entities_project_tenant_active_type, whose
        # (project_id, tenant_id, entity_type) prefix
        # ix_entities_project_tenant_source_scope already serves.
        Index(
            "ix_entities_active_branch_type",
            "project_id",
            "project_branch_id",
            "entity_type",
            postgresql_where=text("archived_at IS NULL"),
            postgresql_include=["tenant_id", "valid_from", "updated_at", "id", "access_tuple_id"],
        ),
        # Both active-time arms: a future end, or a NULL end with a recent
        # start. The latter uses equality on valid_to before ranging on start.
        Index(
            "ix_entities_active_type_valid_time",
            "project_id",
            "entity_type",
            "valid_to",
            "valid_from",
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index(
            "ix_entities_project_tenant_source_asset",
            "project_id",
            "tenant_id",
            "source_asset_kind",
            "source_asset_id",
            "id",
            postgresql_where=text("archived_at IS NULL"),
        ),
        # ix_entities_project_tenant_source_identity was dropped (0467): zero
        # lifetime scans in production — every query it was shaped for lands
        # on ix_entities_project_tenant_source_scope, whose INCLUDE covers
        # source_identity_key. At 320MB it was pure write amplification on a
        # 21-index table where no update is HOT.
        Index(
            "ix_entities_project_tenant_source_scope",
            "project_id",
            "tenant_id",
            "entity_type",
            "source_asset_id",
            "source_mapping_id",
            postgresql_where=text("archived_at IS NULL"),
            postgresql_include=["source_identity_key"],
        ),
        Index(
            "ix_entities_archived_source_identity",
            "project_id",
            "tenant_id",
            "project_branch_id",
            "entity_type",
            "source_asset_id",
            "source_mapping_id",
            "source_identity_key",
            postgresql_where=text("archived_at IS NOT NULL AND source_identity_key IS NOT NULL"),
        ),
        Index(
            "ix_entities_project_tenant_active_updated",
            "project_id",
            "tenant_id",
            "updated_at",
            postgresql_where=text("archived_at IS NULL"),
        ),
        # The unified workspace orders each kind by updated_at before taking a
        # small candidate page. tenant_id cannot lead that ordering: tenant
        # visibility is an OR during backfill, and system administrators do not
        # bind it at all. Keep this project-ordered so PostgreSQL can stop after
        # the requested page instead of sorting every entity in the project.
        Index(
            "ix_entities_project_active_workspace_updated",
            "project_id",
            text("updated_at DESC"),
            "id",
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index(
            "ix_entities_main_active_name",
            "project_id",
            "canonical_name",
            postgresql_where=text("archived_at IS NULL AND project_branch_id IS NULL"),
        ),
        # Main must not walk recently rebuilt branch rows before its first page.
        Index(
            "ix_entities_main_active_workspace_updated",
            "project_id",
            text("updated_at DESC"),
            "id",
            postgresql_where=text("archived_at IS NULL AND project_branch_id IS NULL"),
        ),
        # Branch twins of the two Main-only indexes (migration 0598). Once a
        # merged branch's rows count as Main, each Main read runs one arm per
        # index (``main_arms_sql``); these serve the member arm.
        Index(
            "ix_entities_branch_active_name",
            "project_id",
            "canonical_name",
            "project_branch_id",
            postgresql_where=text("archived_at IS NULL AND project_branch_id IS NOT NULL"),
        ),
        Index(
            "ix_entities_branch_active_workspace_updated",
            "project_id",
            "project_branch_id",
            text("updated_at DESC"),
            "id",
            postgresql_where=text("archived_at IS NULL AND project_branch_id IS NOT NULL"),
        ),
        # The entity browser's default ordering (mention_count DESC, id) —
        # without this, a project page is a full-project bitmap scan + top-N
        # sort, many seconds cold on a large project. No
        # tenant_id: the read model's tenant predicate is an OR the planner
        # cannot pin, and including it would break the sorted-scan property
        # (a project has exactly one tenant; the row filter is free).
        Index(
            "ix_entities_project_active_mentions",
            "project_id",
            text("mention_count DESC"),
            "id",
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index(
            "ix_entities_project_tenant_id_integrity_cover",
            "project_id",
            "tenant_id",
            "id",
            postgresql_include=["archived_at", "entity_type"],
        ),
        Index(
            "ix_entities_active_type_normalized_name",
            "project_id",
            "tenant_id",
            "entity_type",
            text("(nullif(lower(regexp_replace(trim(canonical_name), '\\s+', ' ', 'g')), ''))"),
            postgresql_where=text("archived_at IS NULL"),
            postgresql_include=["id", "canonical_name", "source_asset_kind", "source_asset_id"],
        ),
        Index(
            "ix_entities_document_duplicate_blocks",
            "project_id",
            "tenant_id",
            "source_asset_id",
            "write_scope",
            "entity_type",
            text("(lower(trim(canonical_name)))"),
            postgresql_where=text(
                "archived_at IS NULL "
                "AND source_asset_kind = 'document' "
                "AND source_asset_id IS NOT NULL "
                "AND write_scope IS NOT NULL"
            ),
            postgresql_include=["id", "created_at"],
        ),
        # ix_entities_active_non_document_authority was dropped (0467): zero
        # lifetime scans — the planner always answers its predicate from
        # a (project_id, tenant_id, entity_type) index plus a row filter. 194MB of
        # write amplification for nothing.
        # Branch purge and merge find a branch's rows through this (named for
        # the managed-pipeline test runs it was first built for).
        Index(
            "ix_entities_test_run_id",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        # Name search (trigram similarity and ILIKE) on canonical_name.
        Index(
            "idx_entities_name_trgm",
            "canonical_name",
            postgresql_using="gin",
            postgresql_ops={"canonical_name": "gin_trgm_ops"},
        ),
        # Entity-resolution name rules match on this normalized form (0440);
        # ix_entities_active_type_normalized_name indexes a different one.
        Index(
            "ix_entities_active_type_rule_name",
            "project_id",
            "tenant_id",
            "entity_type",
            text("(btrim(regexp_replace(lower(canonical_name), '[^a-z0-9]+', ' ', 'g')))"),
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index(
            "ix_entities_project_source_document_prop",
            "project_id",
            text("((properties ->> '__source_document__'))"),
            postgresql_where=text("(properties ->> '__source_document__') IS NOT NULL"),
        ),
        # Bounded relationship hydration joins staged target keys to their
        # visible endpoint (0517).
        Index(
            "ix_entities_target_endpoint_probe",
            "project_id",
            "tenant_id",
            "entity_type",
            "id",
            postgresql_include=["project_branch_id"],
        ),
    )
