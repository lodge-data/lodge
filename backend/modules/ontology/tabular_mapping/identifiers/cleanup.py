"""Cleanup helpers for source-defined tabular identifier claims."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_text_rows
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.base import utcnow
from backend.modules.ontology.identity_resolution.types import _normalize_key

INSERTED_CLAIM_IDS_TABLE = "tmp_source_defined_inserted_claim_ids"
SHADOW_REVOKED_REASON = "superseded_by_source_defined_identifier_claim"


def revoke_unlocated_shadow_identifier_claims_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None = None,
) -> int:
    """Sweep a whole project for generic claims superseded by located claims.

    Writers revoke shadows of the claims they write, batch by batch. This
    full sweep is the audit script's backlog repair, not a write-path step:
    it scans every located claim in the project.
    """

    revoked_at = utcnow()
    result = session.execute(
        text(
            f"""
            WITH located_source_defined AS (
                SELECT DISTINCT
                    entity_id,
                    namespace_name,
                    normalized_value
                FROM entity_identifier_claims claim
                WHERE claim.project_id = :project_id
                  AND {
                same_scope_sql(
                    "claim.project_branch_id",
                    ":project_branch_id",
                    left_table="entity_identifier_claims",
                )
            }
                  AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                       OR claim.tenant_id = :tenant_id)
                  AND (:entity_type_name IS NULL
                       OR claim.entity_type_name = :entity_type_name)
                  AND claim.revoked_at IS NULL
                  AND claim.entity_id IS NOT NULL
                  AND claim.entity_tabular_contribution_id IS NOT NULL
                  AND claim.source_locator IS NOT NULL
                  AND claim.source_locator != 'null'::jsonb
            ),
            shadow_claims AS (
                SELECT shadow.id
                FROM entity_identifier_claims shadow
                JOIN located_source_defined located
                  ON located.entity_id = shadow.entity_id
                 AND located.namespace_name = shadow.namespace_name
                 AND located.normalized_value = shadow.normalized_value
                WHERE shadow.project_id = :project_id
                  AND {
                same_scope_sql(
                    "shadow.project_branch_id",
                    ":project_branch_id",
                    left_table="entity_identifier_claims",
                )
            }
                  AND ((:tenant_id IS NULL AND shadow.tenant_id IS NULL)
                       OR shadow.tenant_id = :tenant_id)
                  AND (:entity_type_name IS NULL
                       OR shadow.entity_type_name = :entity_type_name)
                  AND shadow.revoked_at IS NULL
                  AND shadow.entity_tabular_contribution_id IS NULL
                  AND shadow.ontology_entity_contribution_id IS NULL
                  AND (
                      shadow.source_locator IS NULL
                      OR shadow.source_locator = 'null'::jsonb
                  )
            )
            UPDATE entity_identifier_claims claim
               SET revoked_at = :revoked_at,
                   updated_at = :revoked_at,
                   metadata_json = claim.metadata_json || jsonb_build_object(
                       'revoked_reason', '{SHADOW_REVOKED_REASON}'
                   )
            WHERE claim.id IN (SELECT id FROM shadow_claims)
            RETURNING claim.id
            """
        ),
        {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "project_branch_id": current_project_branch_id(),
            "entity_type_name": _normalize_key(entity_type_name)
            if entity_type_name is not None
            else None,
            "revoked_at": revoked_at,
        },
    )
    return len(result.fetchall())


def revoke_superseded_source_defined_identifier_claims(
    session: Session,
    *,
    inserted_claim_ids: list[uuid.UUID],
) -> int:
    """Keep active source-defined tabular claims idempotent across reruns."""

    if not inserted_claim_ids:
        return 0
    _stage_inserted_claim_ids(session, inserted_claim_ids=inserted_claim_ids)
    return revoke_superseded_staged_source_defined_identifier_claims(session)


def revoke_superseded_staged_source_defined_identifier_claims(session: Session) -> int:
    """Revoke older duplicates of the claim ids in ``INSERTED_CLAIM_IDS_TABLE``.

    Writers that already hold the ids server-side fill the table created by
    ``create_inserted_claim_ids_table`` themselves instead of round-tripping
    every id through Python.
    """

    if session.get_bind().dialect.name == "postgresql":
        session.execute(text(f"ANALYZE {INSERTED_CLAIM_IDS_TABLE}"))
    _stage_inserted_claim_keys(session)
    revoked_at = utcnow()
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SET LOCAL enable_nestloop = off"))
    result = session.execute(
        text(
            f"""
            WITH superseded_claims AS (
                SELECT DISTINCT older.id
                FROM entity_identifier_claims older
                JOIN tmp_source_defined_inserted_claim_keys inserted
                 ON inserted.project_id = older.project_id
                 AND {
                same_scope_sql(
                    "inserted.project_branch_id",
                    "older.project_branch_id",
                    left_table="tmp_source_defined_inserted_claim_keys",
                    right_table="entity_identifier_claims",
                )
            }
                 AND inserted.entity_id = older.entity_id
                 AND inserted.namespace_name = older.namespace_name
                 AND inserted.normalized_value = older.normalized_value
                 AND inserted.source_asset_kind = older.source_asset_kind
                 AND inserted.source_asset_id = older.source_asset_id
                 AND inserted.mapping_id = older.metadata_json->>'mapping_id'
                 AND inserted.source_column = older.metadata_json->>'source_column'
                 AND inserted.row_key = older.source_locator->>'row_key'
                 AND (
                     inserted.tenant_id = older.tenant_id
                     OR (
                         inserted.tenant_id IS NULL
                         AND older.tenant_id IS NULL
                     )
                 )
                WHERE older.revoked_at IS NULL
                  AND older.source_locator IS NOT NULL
                  AND older.source_locator != 'null'::jsonb
                  AND older.source_locator ? 'row_key'
                  AND older.metadata_json->>'source' IN (
                      'tabular_mapping.identity_resolution',
                      'tabular_mapping.identity_resolution.backfill'
                  )
                  AND (
                      older.created_at < inserted.created_at
                      OR (
                          older.created_at = inserted.created_at
                          AND older.id < inserted.id
                      )
                  )
            )
            UPDATE entity_identifier_claims claim
               SET revoked_at = :revoked_at,
                   updated_at = :revoked_at,
                   metadata_json = claim.metadata_json || jsonb_build_object(
                       'revoked_reason',
                       'superseded_by_source_defined_identifier_claim_rerun'
                   )
            WHERE claim.id IN (SELECT id FROM superseded_claims)
            RETURNING claim.id
            """
        ),
        {
            "revoked_at": revoked_at,
        },
    )
    return len(result.fetchall()) + _revoke_unlocated_shadows_of_staged_claims(session)


def unlocated_shadow_claims_sql(*, live_relation: str, owner_predicate: str) -> str:
    """Select the generic claims that located live claims supersede.

    A shadow is an active claim with no contribution and no source locator
    that carries the same entity, namespace, and value as a located tabular
    claim. Each live row costs one probe of
    ``ix_id_claims_active_project_entity_namespace``, so the work follows the
    batch being written, never the size of the project's claim table.
    ``owner_predicate`` relates ``shadow`` to ``live`` on branch ownership.
    """

    return f"""SELECT shadow.id
FROM {live_relation} live
CROSS JOIN LATERAL (
    SELECT shadow.id
    FROM entity_identifier_claims shadow
    WHERE shadow.project_id = live.project_id
      AND (
          shadow.tenant_id = live.tenant_id
          OR (shadow.tenant_id IS NULL AND live.tenant_id IS NULL)
      )
      AND shadow.entity_id = live.entity_id
      AND shadow.namespace_name = live.namespace_name
      AND shadow.normalized_value = live.normalized_value
      AND {owner_predicate}
      AND shadow.revoked_at IS NULL
      AND shadow.entity_tabular_contribution_id IS NULL
      AND shadow.ontology_entity_contribution_id IS NULL
      AND (shadow.source_locator IS NULL OR shadow.source_locator = 'null'::jsonb)
    OFFSET 0
) shadow
WHERE live.revoked_at IS NULL
  AND live.entity_id IS NOT NULL
  AND live.entity_tabular_contribution_id IS NOT NULL
  AND live.source_locator IS NOT NULL
  AND live.source_locator != 'null'::jsonb"""


def _revoke_unlocated_shadows_of_staged_claims(session: Session) -> int:
    """Revoke the generic claims superseded by the staged inserted claims."""

    live_relation = f"""(
        SELECT claim.*
        FROM entity_identifier_claims claim
        JOIN {INSERTED_CLAIM_IDS_TABLE} inserted ON inserted.id = claim.id
    )"""
    shadow_sql = unlocated_shadow_claims_sql(
        live_relation=live_relation,
        owner_predicate=same_scope_sql(
            "shadow.project_branch_id",
            "live.project_branch_id",
            left_table="entity_identifier_claims",
            right_table="entity_identifier_claims",
        ),
    )
    revoked_at = utcnow()
    result = session.execute(
        text(
            f"""
            UPDATE entity_identifier_claims claim
               SET revoked_at = :revoked_at,
                   updated_at = :revoked_at,
                   metadata_json = claim.metadata_json || jsonb_build_object(
                       'revoked_reason', '{SHADOW_REVOKED_REASON}'
                   )
            WHERE claim.id IN ({shadow_sql})
            RETURNING claim.id
            """
        ),
        {"revoked_at": revoked_at},
    )
    return len(result.fetchall())


def _stage_inserted_claim_keys(session: Session) -> None:
    session.execute(text("DROP TABLE IF EXISTS pg_temp.tmp_source_defined_inserted_claim_keys"))
    session.execute(
        text(
            f"""
            CREATE TEMPORARY TABLE tmp_source_defined_inserted_claim_keys
            ON COMMIT DROP AS
            SELECT
                claim.id,
                claim.created_at,
                claim.project_id,
                claim.project_branch_id,
                claim.tenant_id,
                claim.entity_id,
                claim.namespace_name,
                claim.normalized_value,
                claim.source_asset_kind,
                claim.source_asset_id,
                claim.metadata_json->>'mapping_id' AS mapping_id,
                claim.metadata_json->>'source_column' AS source_column,
                claim.source_locator->>'row_key' AS row_key
            FROM entity_identifier_claims claim
            JOIN {INSERTED_CLAIM_IDS_TABLE} inserted
              ON inserted.id = claim.id
            WHERE claim.revoked_at IS NULL
              AND claim.entity_id IS NOT NULL
              AND claim.source_asset_id IS NOT NULL
              AND claim.source_locator IS NOT NULL
              AND claim.source_locator != 'null'::jsonb
              AND claim.source_locator ? 'row_key'
              AND claim.metadata_json->>'source' IN (
                  'tabular_mapping.identity_resolution',
                  'tabular_mapping.identity_resolution.backfill'
              )
              AND claim.metadata_json ? 'mapping_id'
              AND claim.metadata_json ? 'source_column'
            """
        )
    )
    if session.get_bind().dialect.name == "postgresql":
        session.execute(
            text(
                """
                CREATE INDEX tmp_source_defined_inserted_claim_keys_lookup
                    ON tmp_source_defined_inserted_claim_keys (
                        project_id,
                        project_branch_id,
                        entity_id,
                        namespace_name,
                        normalized_value,
                        source_asset_kind,
                        source_asset_id,
                        mapping_id,
                        source_column,
                        row_key,
                        tenant_id
                    )
                """
            )
        )
        session.execute(text("ANALYZE tmp_source_defined_inserted_claim_keys"))


def _stage_inserted_claim_ids(
    session: Session,
    *,
    inserted_claim_ids: list[uuid.UUID],
) -> None:
    """Stage high-volume inserted claim IDs without giant UUID-array predicates."""

    create_inserted_claim_ids_table(session)
    copy_insert_text_rows(
        session,
        table_name=INSERTED_CLAIM_IDS_TABLE,
        column_names=["id"],
        rows=[(claim_id,) for claim_id in inserted_claim_ids],
    )


def create_inserted_claim_ids_table(session: Session) -> None:
    """Create the empty transaction-scoped id staging table for the revoke pass."""

    session.execute(text(f"DROP TABLE IF EXISTS pg_temp.{INSERTED_CLAIM_IDS_TABLE}"))
    session.execute(
        text(
            f"""
            CREATE TEMPORARY TABLE {INSERTED_CLAIM_IDS_TABLE} (
                id uuid PRIMARY KEY
            ) ON COMMIT DROP
            """
        )
    )


def revoke_superseded_source_defined_identifier_claims_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str | None = None,
) -> int:
    """Revoke active duplicate source-defined tabular claims for a project."""

    revoked_at = utcnow()
    result = session.execute(
        text(
            """
            WITH ranked_claims AS (
                SELECT
                    claim.id,
                    row_number() OVER (
                        PARTITION BY
                            claim.entity_id,
                            claim.namespace_name,
                            claim.normalized_value,
                            claim.source_asset_kind,
                            claim.source_asset_id,
                            claim.metadata_json->>'mapping_id',
                            claim.metadata_json->>'source_column',
                            claim.source_locator->>'row_key'
                        ORDER BY claim.created_at DESC, claim.id DESC
                    ) AS claim_rank
                FROM entity_identifier_claims claim
                WHERE claim.project_id = :project_id
                  AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                       OR claim.tenant_id = :tenant_id)
                  AND (:entity_type_name IS NULL
                       OR claim.entity_type_name = :entity_type_name)
                  AND claim.revoked_at IS NULL
                  AND claim.entity_id IS NOT NULL
                  AND claim.source_asset_id IS NOT NULL
                  AND claim.source_locator IS NOT NULL
                  AND claim.source_locator != 'null'::jsonb
                  AND claim.source_locator ? 'row_key'
                  AND claim.metadata_json->>'source' IN (
                      'tabular_mapping.identity_resolution',
                      'tabular_mapping.identity_resolution.backfill'
                  )
                  AND claim.metadata_json ? 'mapping_id'
                  AND claim.metadata_json ? 'source_column'
            ),
            superseded_claims AS (
                SELECT id
                FROM ranked_claims
                WHERE claim_rank > 1
            )
            UPDATE entity_identifier_claims claim
               SET revoked_at = :revoked_at,
                   updated_at = :revoked_at,
                   metadata_json = claim.metadata_json || jsonb_build_object(
                       'revoked_reason',
                       'superseded_by_source_defined_identifier_claim_rerun'
                   )
            WHERE claim.id IN (SELECT id FROM superseded_claims)
            RETURNING claim.id
            """
        ),
        {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "entity_type_name": _normalize_key(entity_type_name)
            if entity_type_name is not None
            else None,
            "revoked_at": revoked_at,
        },
    )
    return len(result.fetchall())


__all__ = [
    "INSERTED_CLAIM_IDS_TABLE",
    "create_inserted_claim_ids_table",
    "revoke_superseded_source_defined_identifier_claims",
    "revoke_superseded_staged_source_defined_identifier_claims",
    "revoke_superseded_source_defined_identifier_claims_for_project",
    "revoke_unlocated_shadow_identifier_claims_for_project",
    "unlocated_shadow_claims_sql",
    "SHADOW_REVOKED_REASON",
]
