"""Bulk persistence for tabular identifier claim values."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import Table, text
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_values
from backend.core.io.postgres_staging import (
    clear_reusable_copy_stage,
    replace_reusable_copy_stage,
)
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.modules.ontology.identity_resolution.claims.write_locks import (
    acquire_identifier_claim_scope_locks,
    identifier_claim_value_scopes,
)
from backend.modules.ontology.tabular_mapping.common import _json_hash
from backend.modules.ontology.tabular_mapping.identifiers.cleanup import (
    SHADOW_REVOKED_REASON,
    revoke_superseded_source_defined_identifier_claims,
    unlocated_shadow_claims_sql,
)

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

KIND_IDENTIFIER_CLAIM_ID = "identifier_claim_id"

_COPY_CHUNK_SIZE = 5000
_STAGE_TABLE = "tmp_tabular_identifier_claim_values"
_JSON_COLUMNS = frozenset({"source_locator", "metadata_json"})
_CLAIMS = "entity_identifier_claims"


def _same_owner_sql(claim: str, other: str) -> str:
    """Stored claim ``claim`` belongs to the owner of claim row ``other``.

    ``other`` is a staged or live claim: Main (``NULL``, or a merged member's
    label on a live row) matches every Main claim, members included; a branch
    matches its own label.
    """

    return f"""(
        {claim}.project_branch_id = {other}.project_branch_id
        OR ({main_owned_sql(other, table=_CLAIMS)} AND {main_owned_sql(claim, table=_CLAIMS)})
    )"""


#: The logical identity of one source-defined claim: the same key the rerun
#: revoke pass in ``cleanup`` uses to decide that an older claim is superseded.
#: A staged row that matches an active claim on this key is that claim. The
#: equality columns bound one probe of ``ix_id_claims_active_source_key``;
#: tenant and owner are checked inside that probe, written as ORs of
#: indexable arms rather than ``IS NOT DISTINCT FROM``, which no btree serves.
#: The owner, not the raw label, must match: a Main claim is the same claim as
#: a merged member's still-labelled one, or every Main rebuild after a merge
#: re-inserts each claim and then revokes the member's copy.
_CLAIM_KEY_MATCH_SQL = f"""
    claim.project_id = staged.project_id
    AND (
        claim.tenant_id = staged.tenant_id
        OR (claim.tenant_id IS NULL AND staged.tenant_id IS NULL)
    )
    AND claim.entity_id = staged.entity_id
    AND claim.namespace_name = staged.namespace_name
    AND claim.normalized_value = staged.normalized_value
    AND claim.source_asset_kind = staged.source_asset_kind
    AND claim.source_asset_id = staged.source_asset_id
    AND {_same_owner_sql("claim", "staged")}
    AND claim.metadata_json->>'mapping_id' = staged.metadata_json->>'mapping_id'
    AND claim.metadata_json->>'source_column' = staged.metadata_json->>'source_column'
    AND claim.source_locator->>'row_key' = staged.source_locator->>'row_key'
    AND claim.revoked_at IS NULL
    AND claim.metadata_json->>'source' IN (
        'tabular_mapping.identity_resolution',
        'tabular_mapping.identity_resolution.backfill'
    )
"""

#: Identity and lifecycle fields retained when changed evidence refreshes an
#: existing logical claim. The refresh writes the new evidence and provenance.
_PRESERVED_COLUMNS = frozenset(
    {"id", "created_at", "revoked_at", "revoked_by", "project_branch_id"}
)
# Unchanged tabular entity, contribution, and claim evidence retains the
# projection/materialization that last changed it. The completed materialization
# run audits re-observation. Rewriting these duplicate columns would turn an
# otherwise unchanged claim into a non-HOT update across every index on this
# high-cardinality table.
_VOLATILE_COLUMNS = frozenset(
    {
        "id",
        "created_at",
        "updated_at",
        "projection_run_id",
        "source_materialization_id",
        "revoked_at",
        "revoked_by",
    }
)
_STABLE_COLUMNS = tuple(
    column.name
    for column in cast(Table, cast(Any, EntityIdentifierClaim).__table__).columns
    if column.name not in _VOLATILE_COLUMNS
)


def identifier_claim_logical_key(value: dict[str, Any]) -> tuple[Any, ...]:
    metadata = value.get("metadata_json") or {}
    locator = value.get("source_locator") or {}
    return tuple(
        value.get(k)
        for k in (
            "project_id",
            "tenant_id",
            "project_branch_id",
            "entity_id",
            "namespace_name",
            "normalized_value",
            "source_asset_kind",
            "source_asset_id",
        )
    ) + (metadata.get("mapping_id"), metadata.get("source_column"), locator.get("row_key"))


def identifier_claim_stable_evidence_key(value: dict[str, Any]) -> str:
    """Hash every persisted field whose change requires a claim refresh."""

    return _json_hash(tuple(value.get(column) for column in _STABLE_COLUMNS))


def persist_identifier_claim_values(
    session: Session,
    values: list[dict[str, Any]],
) -> int:
    """Persist a standalone batch after acquiring every represented scope."""

    if not values:
        return 0
    acquire_identifier_claim_scope_locks(session, identifier_claim_value_scopes(values))
    return _persist_identifier_claim_values_owned(session, values)


def _persist_identifier_claim_values_owned(
    session: Session,
    values: list[dict[str, Any]],
    *,
    observed_run: tuple[uuid.UUID, uuid.UUID] | None = None,
) -> int:
    """Persist values after the materialization boundary acquired union ownership.

    On Postgres the batch is COPY-staged and only claims with
    no active counterpart are inserted; an active claim with the same logical
    key is refreshed in place only when evidence changed, so a rerun over
    unchanged rows performs no claim update. The rerun revoke pass still sees
    matched and inserted claims, so any older duplicate is revoked.
    """

    if not values:
        return 0
    table = cast(Table, cast(Any, EntityIdentifierClaim).__table__)
    if session.get_bind().dialect.name == "postgresql":
        return _merge_staged_claims(session, table=table, values=values, observed_run=observed_run)
    for chunk in _chunks(values, _COPY_CHUNK_SIZE):
        copy_insert_values(session, table=table, values=chunk)
    revoke_superseded_source_defined_identifier_claims(
        session,
        inserted_claim_ids=[value["id"] for value in values if value.get("id")],
    )
    return len(values)


def _matched_claims_sql(*, staged_relation: str, claim_table: str) -> str:
    """Probe the latest active claim without scanning unrelated claim keys."""

    return f"""SELECT DISTINCT ON (staged.id) staged.id AS staged_id, claim.id AS claim_id
FROM {staged_relation} staged
CROSS JOIN LATERAL (
    SELECT claim.id, claim.created_at
    FROM {claim_table} claim
    WHERE {_CLAIM_KEY_MATCH_SQL}
    ORDER BY claim.created_at DESC, claim.id DESC
    LIMIT 1
) claim
ORDER BY staged.id, claim.created_at DESC, claim.id DESC"""


def _superseded_claims_sql(*, live_relation: str, claim_table: str) -> str:
    """Build the bounded supersession probe used by the merge and plan test."""

    return f"""SELECT DISTINCT older.id
FROM {live_relation} live
CROSS JOIN LATERAL (
    SELECT older.id
    FROM {claim_table} older
    WHERE older.project_id = live.project_id
      AND older.entity_id = live.entity_id
      AND older.namespace_name = live.namespace_name
      AND older.normalized_value = live.normalized_value
      AND older.source_asset_kind = live.source_asset_kind
      AND older.source_asset_id = live.source_asset_id
      AND (
          older.tenant_id = live.tenant_id
          OR (older.tenant_id IS NULL AND live.tenant_id IS NULL)
      )
      AND {_same_owner_sql("older", "live")}
      AND older.metadata_json->>'mapping_id'
          = live.metadata_json->>'mapping_id'
      AND older.metadata_json->>'source_column'
          = live.metadata_json->>'source_column'
      AND older.source_locator->>'row_key'
          = live.source_locator->>'row_key'
      AND older.metadata_json->>'source' IN (
          'tabular_mapping.identity_resolution',
          'tabular_mapping.identity_resolution.backfill'
      )
      AND older.id != live.id
      AND older.revoked_at IS NULL
      AND (older.created_at, older.id) < (live.created_at, live.id)
    OFFSET 0
) older"""


def _merge_staged_claims(
    session: Session,
    *,
    table: Table,
    values: list[dict[str, Any]],
    observed_run: tuple[uuid.UUID, uuid.UUID] | None = None,
) -> int:
    """Refresh, insert, and revoke a bounded batch from a reusable COPY stage."""

    session.execute(text("SET LOCAL enable_nestloop = on"))
    refreshed = [column.name for column in table.columns if column.name not in _PRESERVED_COLUMNS]
    assignments = ", ".join(f"{column} = staged.{column}" for column in refreshed)
    columns = ", ".join(column.name for column in table.columns)
    # A match is same-owner by construction; a merged member's claim keeps
    # its label, so the label is not evidence of a change.
    compared = [column for column in _STABLE_COLUMNS if column != "project_branch_id"]
    stored_values = ", ".join(f"claim.{column}" for column in compared)
    staged_values = ", ".join(f"staged.{column}" for column in compared)
    superseded_sql = _superseded_claims_sql(
        live_relation="live",
        claim_table=table.name,
    )
    matched_sql = _matched_claims_sql(staged_relation="staged", claim_table=table.name)
    # Shadows are unlocated, superseded rows are located: the sets are disjoint.
    shadow_sql = unlocated_shadow_claims_sql(
        live_relation="live",
        owner_predicate=_same_owner_sql("shadow", "live"),
    )
    replace_reusable_copy_stage(
        session,
        stage_table=_STAGE_TABLE,
        like_table=table.name,
        column_names=tuple(column.name for column in table.columns),
        rows=values,
        json_columns=_JSON_COLUMNS,
        analyze=True,
    )
    observation = (
        ""
        if observed_run is None
        else """, observed AS (
        INSERT INTO tabular_materialization_run_keys (run_id, generation, kind, key, is_new)
        SELECT :observed_run_id, :observed_generation, 'identifier_claim_id', id::text, false
        FROM live ON CONFLICT DO NOTHING RETURNING key
    )"""
    )
    result = session.execute(
        text(
            f"""
            WITH staged AS MATERIALIZED (
                SELECT * FROM {_STAGE_TABLE}
            ),
            matched AS MATERIALIZED (
            {matched_sql}
            ),
            refreshed AS (
              UPDATE {table.name} claim
               SET {assignments}
              FROM staged
              JOIN matched ON matched.staged_id = staged.id
             WHERE claim.id = matched.claim_id
               AND ({stored_values}) IS DISTINCT FROM ({staged_values})
             RETURNING claim.*
            ),
            inserted AS (
              INSERT INTO {table.name} ({columns})
                SELECT {columns}
                  FROM staged
                 WHERE NOT EXISTS (
                     SELECT 1 FROM matched WHERE matched.staged_id = staged.id
                 )
              RETURNING *
            ),
            live AS MATERIALIZED (
              -- Matched rows are live even when the semantic delta filter
              -- correctly avoided rewriting them. The logical-key columns
              -- used by supersession do not change in ``refreshed``.
              SELECT claim.*
              FROM {table.name} claim
              JOIN matched ON matched.claim_id = claim.id
              UNION ALL
              SELECT * FROM inserted
            ),
            superseded AS (
              {superseded_sql}
            ), shadowed AS (
              {shadow_sql}
            ), retired AS (
            UPDATE {table.name} claim
               SET revoked_at = now(), updated_at = now(),
                   metadata_json = claim.metadata_json || jsonb_build_object(
                     'revoked_reason',
                     CASE WHEN claim.id IN (SELECT id FROM shadowed)
                          THEN '{SHADOW_REVOKED_REASON}'
                          ELSE 'superseded_by_source_defined_identifier_claim_rerun'
                     END
                   )
             WHERE claim.id IN (SELECT id FROM superseded UNION SELECT id FROM shadowed)
             RETURNING claim.id
            ){observation}
            SELECT count(*) FROM {"observed" if observed_run is not None else "live"}
            """
        ),
        {"observed_run_id": observed_run[0], "observed_generation": observed_run[1]}
        if observed_run is not None
        else {},
    )
    count = int(result.scalar_one())
    clear_reusable_copy_stage(session, _STAGE_TABLE)
    return count


def observe_reused_claim_values(
    session: Session,
    result: MaterializedRows,
    values: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Resolve provisional reuse IDs through the existing source-key index."""
    if not values or session.get_bind().dialect.name != "postgresql":
        return values, 0
    keys = [
        {
            **{
                k: value.get(k)
                for k in (
                    "id",
                    "project_id",
                    "tenant_id",
                    "project_branch_id",
                    "entity_id",
                    "namespace_name",
                    "normalized_value",
                    "source_asset_kind",
                    "source_asset_id",
                )
            },
            "metadata_json": {
                k: (value.get("metadata_json") or {}).get(k)
                for k in ("mapping_id", "source_column")
            },
            "source_locator": {"row_key": (value.get("source_locator") or {}).get("row_key")},
        }
        for value in values
    ]
    scratch = result.scratch
    matched = _matched_claims_sql(staged_relation="staged", claim_table="entity_identifier_claims")
    records = session.execute(
        text(f"""
        WITH staged AS MATERIALIZED (
            SELECT * FROM jsonb_to_recordset(CAST(:keys AS jsonb)) AS r(
                id uuid, project_id uuid, tenant_id uuid, project_branch_id uuid, entity_id uuid,
                namespace_name text, normalized_value text, source_asset_kind text,
                source_asset_id uuid, metadata_json jsonb, source_locator jsonb)
        ), matched AS MATERIALIZED ({matched}), observed AS (
            INSERT INTO tabular_materialization_run_keys (run_id, generation, kind, key, is_new)
            SELECT CAST(:run_id AS uuid), CAST(:generation AS uuid), 'identifier_claim_id',
                   claim_id::text, false
            FROM matched WHERE CAST(:run_id AS uuid) IS NOT NULL
            ON CONFLICT DO NOTHING RETURNING key
        )
        SELECT staged.id, matched.claim_id, observed.key
        FROM staged LEFT JOIN matched ON matched.staged_id = staged.id
        LEFT JOIN observed ON observed.key = matched.claim_id::text
    """),
        {
            "keys": json.dumps(keys, default=str),
            "run_id": scratch.run_id if scratch else None,
            "generation": scratch.generation if scratch else None,
        },
    ).all()
    missing = {row[0] for row in records if row[1] is None}
    if scratch is None:
        ids = {row[1] for row in records if row[1] is not None}
        count = len(ids - result.observed_identifier_claim_ids)
        result.observed_identifier_claim_ids.update(ids)
    else:
        count = sum(row[2] is not None for row in records)
    return [value for value in values if value["id"] in missing], count


def persist_materialization_identifier_claims(session: Session, result: MaterializedRows) -> None:
    scratch = result.scratch
    values = result.pending_identifier_claim_values
    count = _persist_identifier_claim_values_owned(
        session,
        values,
        observed_run=(scratch.run_id, scratch.generation) if scratch is not None else None,
    )
    if scratch is None:
        if session.get_bind().dialect.name == "postgresql":
            _, count = observe_reused_claim_values(session, result, values)
        else:
            ids = {value["id"] for value in values}
            count = len(ids - result.observed_identifier_claim_ids)
            result.observed_identifier_claim_ids.update(ids)
    result.identifier_claim_count = max(0, result.identifier_claim_count + count - len(values))


def _chunks(values: list[dict[str, Any]], size: int) -> Iterable[list[dict[str, Any]]]:
    for index in range(0, len(values), size):
        yield values[index : index + size]


__all__ = ["persist_identifier_claim_values"]
