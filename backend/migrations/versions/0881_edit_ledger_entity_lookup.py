"""Answer an entity's edit-ledger rows from an index on that entity.

``lodge_entity_ledger_rows`` (0812) matched an entity's own rows and the rows
of the Main entity a branch copy was forked from in one OR. The only index it
could use was the one on ``source_asset_kind``, so every call read every
ledger row of that kind: about 16 ms a call once a project holds tens of
thousands of edits. A new profile calls it twice through
``lodge_ledger_user_overrides`` and ``lodge_ledger_action_writeback``, so a
10,000-entity profile page spent its whole 10-minute statement budget there
and failed at ``entity_profiles.native_sql``.

The function is now the same rows as two disjoint branches, the entity's own
and its fork origin's, each an index lookup on the new
``ix_oec_ledger_source_asset``. The branches are disjoint because a fork
origin is a different entity (``resource_id <> logical_resource_id``), so the
union returns exactly the rows the OR did, in the same precedence.

Revision ID: 0881_edit_ledger_entity_lookup
Revises: 0880_classification_hold_batch
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0881_edit_ledger_entity_lookup"
down_revision = "0880_classification_hold_batch"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_oec_ledger_source_asset"
_INDEX_COLUMNS = ["source_asset_id", "source_asset_kind", "write_scope"]
_FUNCTION_START = "CREATE FUNCTION public.lodge_entity_ledger_rows("
_LEDGER_SQL = Path(__file__).parents[1] / "sql" / "0812_edit_ledger.sql"

LEDGER_ROWS_SQL = """
CREATE OR REPLACE FUNCTION public.lodge_entity_ledger_rows(
    p_entity uuid,p_branch uuid,p_kind text,p_scope text)
RETURNS TABLE(key text,payload jsonb) LANGUAGE sql STABLE
SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT DISTINCT ON (ledger.contribution_key) ledger.contribution_key,ledger.entity_properties
    FROM (
        SELECT c.contribution_key,c.entity_properties,true AS own
        FROM public.ontology_entity_contributions c
        WHERE c.source_asset_id=p_entity AND c.source_asset_kind=p_kind AND c.write_scope=p_scope
          AND c.project_branch_id IS NOT DISTINCT FROM p_branch
        UNION ALL
        SELECT c.contribution_key,c.entity_properties,false AS own
        FROM public.ontology_entity_contributions c
        WHERE c.source_asset_id IN (
                SELECT f.logical_resource_id FROM public.project_branch_changes f
                WHERE f.branch_id=p_branch AND f.resource_kind='entity'
                  AND f.resource_id=p_entity AND f.resource_id<>f.logical_resource_id)
          AND c.source_asset_kind=p_kind AND c.write_scope=p_scope
          AND %MAIN_C%
    ) ledger
    ORDER BY ledger.contribution_key,ledger.own DESC
$fn$;
"""


def _with_main_scope(sql: str) -> str:
    return sql.replace("%MAIN_C%", main_owned_sql("c", table="ontology_entity_contributions"))


def _original_ledger_rows_sql() -> str:
    text = _LEDGER_SQL.read_text()
    start = text.index(_FUNCTION_START)
    end = text.index("$fn$;\n", start) + len("$fn$;\n")
    body = text[start:end].replace(
        _FUNCTION_START, "CREATE OR REPLACE FUNCTION public.lodge_entity_ledger_rows(", 1
    )
    return _with_main_scope(body)


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=INDEX_NAME,
        table_name="ontology_entity_contributions",
        columns=list(_INDEX_COLUMNS),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        expected_fragments=(f"using btree ({', '.join(_INDEX_COLUMNS)})",),
    )
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(_with_main_scope(LEDGER_ROWS_SQL))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(_original_ledger_rows_sql())
    drop_index_concurrently(op, INDEX_NAME)
