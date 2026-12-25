"""Bounded PostgreSQL staging for native entity-profile consolidation."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.modules.ontology.entity_ledger.kinds import source_kind_sql
from backend.modules.ontology.entity_profiles.materialization_inputs import (
    admit_materialization_inputs,
)

_SOURCE_TABLES = (
    (
        "profile_property_rows",
        "ontology_property_provenance",
        "entity_id",
        (
            "entity_id",
            "id",
            "property_name",
            "value_fingerprint",
            "source_kind",
            "source_id",
            "status",
            "confidence",
            "updated_at",
            "created_at",
            "projection_run_id",
        ),
    ),
    (
        "profile_tabular_rows",
        "entity_tabular_contributions",
        "entity_id",
        (
            "entity_id",
            "id",
            "mapping_id",
            "row_key",
            "updated_at",
            "created_at",
            "projection_run_id",
        ),
    ),
    (
        "profile_document_rows",
        "entity_document_contributions",
        "entity_id",
        (
            "entity_id",
            "id",
            "document_id",
            "mention_count",
            "updated_at",
            "created_at",
            "projection_run_id",
        ),
    ),
    (
        "profile_source_rows",
        "ontology_entity_contributions",
        "canonical_entity_id",
        (
            "canonical_entity_id",
            "id",
            "source_asset_kind",
            "source_asset_id",
            "contribution_key",
            "status",
            "updated_at",
            "created_at",
            "projection_run_id",
        ),
    ),
)


def stage_profile_sources(session: Session, entity_ids: list[uuid.UUID]) -> dict[str, list[str]]:
    """Stage one exact tenant/project/branch-scoped profile page."""

    admit_materialization_inputs(session, entity_ids)
    params = {"entity_ids": [str(value) for value in entity_ids]}
    temporary_tables = tuple(table_name for table_name, *_ in _SOURCE_TABLES) + (
        "profile_requested_ids",
    )
    for table_name in temporary_tables:
        session.execute(text(f"DROP TABLE IF EXISTS pg_temp.{table_name}"))  # noqa: S608
    session.execute(
        text(
            "CREATE TEMPORARY TABLE profile_requested_ids "
            "(id uuid PRIMARY KEY, tenant_id uuid, project_id uuid NOT NULL, "
            "project_branch_id uuid) ON COMMIT DROP"
        )
    )
    session.execute(
        text(
            "INSERT INTO profile_requested_ids (id, tenant_id, project_id, project_branch_id) "
            "SELECT e.id, e.tenant_id, e.project_id, e.project_branch_id "
            "FROM entities e JOIN unnest(CAST(:entity_ids AS uuid[])) AS ids(id) ON ids.id = e.id"
        ),
        params,
    )
    session.execute(text("ANALYZE profile_requested_ids"))

    for table_name, source_table, entity_column, columns in _SOURCE_TABLES:
        selected_columns = ", ".join(f"source.{column}" for column in columns)
        # Ledgered edits are profile layers, not source evidence.
        evidence_only = (
            f"AND {source_kind_sql('source.source_asset_kind')} "
            if source_table == "ontology_entity_contributions"
            else ""
        )
        same_branch = same_scope_sql(
            "source.project_branch_id",
            "requested.project_branch_id",
            left_table=source_table,
            right_table="profile_requested_ids",
        )
        session.execute(
            text(
                f"CREATE TEMPORARY TABLE {table_name} ON COMMIT DROP AS "
                f"SELECT {selected_columns} "
                f"FROM {source_table} source JOIN profile_requested_ids requested "
                f"ON source.{entity_column} = requested.id "
                "AND source.tenant_id IS NOT DISTINCT FROM requested.tenant_id "
                "AND source.project_id = requested.project_id "
                f"{evidence_only}"
                f"AND {same_branch}"
            )
        )  # noqa: S608
        session.execute(text(f"ANALYZE {table_name}"))  # noqa: S608
    return params


def stage_profile_state(session: Session) -> None:
    """Read the entity/profile page before aggregate-only planner tuning.

    Call after alias overrides are applied so the staged entity digest sees
    their effective values. Only fields consumed by consolidation are copied.
    """
    session.execute(text("DROP TABLE IF EXISTS pg_temp.profile_entities, pg_temp.profile_existing"))
    entity_same_branch = same_scope_sql(
        "e.project_branch_id",
        "r.project_branch_id",
        left_table="entities",
        right_table="profile_requested_ids",
    )
    profile_same_branch = same_scope_sql(
        "ep.project_branch_id",
        "r.project_branch_id",
        left_table="entity_profiles",
        right_table="profile_requested_ids",
    )
    session.execute(
        text(f"""
        CREATE TEMPORARY TABLE profile_entities ON COMMIT DROP AS
        SELECT e.id, e.tenant_id, e.project_id, e.project_branch_id,
               e.canonical_name,
               lodge_readable_properties('entity', e.id, e.properties) AS properties,
               e.context_summary, e.entity_type,
               e.updated_at, e.aliases, e.mention_count, e.source_documents, e.archived_at
        FROM entities e JOIN profile_requested_ids r ON r.id = e.id
         AND e.tenant_id IS NOT DISTINCT FROM r.tenant_id
         AND e.project_id = r.project_id
         AND {entity_same_branch}
    """)
    )
    session.execute(text("ANALYZE profile_entities"))
    session.execute(
        text(f"""
        CREATE TEMPORARY TABLE profile_existing ON COMMIT DROP AS
        SELECT ep.entity_id, ep.xmin::text AS row_version, ep.source_fingerprint, ep.user_overrides,
               ep.action_writeback, ep.user_override_fields, ep.last_user_edit_at
        FROM entity_profiles ep JOIN profile_requested_ids r ON r.id = ep.entity_id
         AND ep.tenant_id IS NOT DISTINCT FROM r.tenant_id
         AND ep.project_id = r.project_id
         AND {profile_same_branch}
    """)
    )
    session.execute(text("ANALYZE profile_existing"))


__all__ = ["stage_profile_sources", "stage_profile_state"]
