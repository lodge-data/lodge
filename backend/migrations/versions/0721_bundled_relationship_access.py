"""Give bundled tabular relationships the access requirements of physical edges.

Revision ID: 0721
Revises: 0733
"""

from __future__ import annotations

import logging
from importlib import import_module
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries, trigger_steps

revision = "0721"
down_revision = "0737"
branch_labels = None
depends_on = None

_BUNDLES = "tabular_relationship_bundles"
_BATCH = 500
_SLOTS_CHECK = "ck_tabular_relationship_bundle_access_slots"

# Frozen policy expressions (0680a): migrations never follow the installer.
_CALLER_TENANT = "(SELECT NULLIF(current_setting('lodge.tenant_id', true), '')::uuid)"
_NO_TENANT = "(SELECT COALESCE(current_setting('lodge.tenant_id', true), '') = '')"
_TENANT = (
    f"({_NO_TENANT} OR tenant_id = {_CALLER_TENANT} OR (tenant_id IS NULL AND "
    f"project_id = ANY (ARRAY(SELECT owned.id FROM projects owned WHERE owned.tenant_id = "
    f"{_CALLER_TENANT} OR owned.tenant_id IS NULL))))"
)
_ROW_VISIBLE = (
    "(SELECT public.lodge_has_access_principal()) AND (access_tuple_id IS NULL OR "
    "access_tuple_id = ANY (ARRAY(SELECT tuple_id FROM public.principal_visible_tuples)))"
)
# Rows not yet stamped (backfill, or an endpoint that has not arrived) stay
# readable only in projects that have no access requirement at all.
_RESOLVED = (
    "(access_resolved OR project_id <> ALL (ARRAY(SELECT public.lodge_access_governed_projects())))"
)

# Frozen per-observation test shared by the bundle views; readers built in
# Python use backend.core.ontology.logical_relationships.bundled_observation_visible_sql.
_OBSERVATION_VISIBLE = (
    "((SELECT NOT row_security_active('public.tabular_relationship_bundles')) OR "
    "(({access} IS NULL OR {access} = ANY (ARRAY(SELECT tuple_id FROM "
    "public.principal_visible_tuples))) AND {relationship} <> ALL (ARRAY(SELECT "
    "public.lodge_access_held_ids('relationship'))) AND {target} <> ALL (ARRAY(SELECT "
    "public.lodge_access_held_ids('entity')))))"
)


def _replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise RuntimeError(f"bundle view fragment not found exactly once: {old[:80]!r}")
    return source.replace(old, new)


def edges_view_sql() -> str:
    source = import_module(
        "backend.migrations.versions.0537_chunked_relationship_bundles"
    )._RELATIONSHIP_EDGES_VIEW_SQL
    source = _replace_once(
        source,
        "        chunk.valid_to_values\n    ) AS bundled_observation(",
        "        chunk.valid_to_values,\n        chunk.access_tuple_ids\n"
        "    ) AS bundled_observation(",
    )
    source = _replace_once(
        source,
        "        valid_to\n    )\n    WHERE chunk.branch_scope_id",
        "        valid_to,\n        access_tuple_id\n    )\n    WHERE "
        + _OBSERVATION_VISIBLE.format(
            access="bundled_observation.access_tuple_id",
            relationship="bundled_observation.relationship_id",
            target="bundled_observation.target_entity_id",
        )
        + "\n      AND chunk.branch_scope_id",
    )
    return source


def evidence_view_sql() -> str:
    source = import_module(
        "backend.migrations.versions.0540_scoped_bundle_evidence_probe"
    ).RELATIONSHIP_EVIDENCE_VIEW_SQL
    marker = "bundle.evidence_ids,\n    bundle.mapping_ordinals\n) AS bundled("
    if source.count(marker) != 1:
        raise RuntimeError("bundle evidence view fragment not found exactly once")
    head, tail = source.split(marker)
    columns_end = tail.index(")")
    tail = tail[:columns_end] + ", access_tuple_id" + tail[columns_end:]
    tail = _replace_once(
        tail,
        "WHERE bundle.project_branch_id IS NOT DISTINCT FROM source_row.project_branch_id",
        "WHERE bundle.project_branch_id IS NOT DISTINCT FROM source_row.project_branch_id\n  AND "
        + _OBSERVATION_VISIBLE.format(
            access="bundled.access_tuple_id",
            relationship="bundled.relationship_id",
            target="bundled.target_entity_id",
        ),
    )
    return (
        head
        + "bundle.evidence_ids,\n    bundle.mapping_ordinals,\n"
        + "    bundle.access_tuple_ids\n) AS bundled("
        + tail
    )


def _sql() -> str:
    return (Path(__file__).parents[1] / "sql" / "0721_bundled_relationship_access.sql").read_text()


def _trigger_statements() -> list[str]:
    statements = [
        f"DROP TRIGGER IF EXISTS zz_lodge_bundle_access ON {_BUNDLES}",
        f"CREATE TRIGGER zz_lodge_bundle_access BEFORE INSERT OR UPDATE ON {_BUNDLES} "
        "FOR EACH ROW EXECUTE FUNCTION lodge_private.stamp_bundle_access()",
    ]
    for operation, references in (
        ("insert", "NEW TABLE AS lodge_new_bundle_rows"),
        ("update", "OLD TABLE AS lodge_old_bundle_rows NEW TABLE AS lodge_new_bundle_rows"),
        ("delete", "OLD TABLE AS lodge_old_bundle_rows"),
    ):
        statements += [
            f"DROP TRIGGER IF EXISTS lodge_bundle_access_{operation} ON {_BUNDLES}",
            f"CREATE TRIGGER lodge_bundle_access_{operation} AFTER {operation.upper()} "
            f"ON {_BUNDLES} REFERENCING {references} FOR EACH STATEMENT "
            "EXECUTE FUNCTION lodge_private.on_bundle_relationship_change()",
        ]
    for operation, references in (
        ("insert", "NEW TABLE AS lodge_new_inputs"),
        ("update", "OLD TABLE AS lodge_old_inputs NEW TABLE AS lodge_new_inputs"),
        ("delete", "OLD TABLE AS lodge_old_inputs"),
    ):
        statements += [
            f"DROP TRIGGER IF EXISTS lodge_grant_inputs_{operation} ON {_BUNDLES}",
            f"CREATE TRIGGER lodge_grant_inputs_{operation} AFTER {operation.upper()} "
            f"ON {_BUNDLES} REFERENCING {references} FOR EACH STATEMENT "
            "EXECUTE FUNCTION lodge_private.guard_grant_input_statement('bundled_relationship')",
        ]
    statements += [
        "DROP TRIGGER IF EXISTS lodge_bundle_access_endpoint_insert ON entities",
        "CREATE TRIGGER lodge_bundle_access_endpoint_insert AFTER INSERT ON entities "
        "REFERENCING NEW TABLE AS lodge_new_bundle_endpoints FOR EACH STATEMENT "
        "EXECUTE FUNCTION lodge_private.on_entity_insert_bundle_access()",
        "DROP TRIGGER IF EXISTS lodge_bundle_access_endpoint_update ON entities",
        "CREATE TRIGGER lodge_bundle_access_endpoint_update AFTER UPDATE ON entities "
        "FOR EACH ROW WHEN (OLD.access_tuple_id IS DISTINCT FROM NEW.access_tuple_id) "
        "EXECUTE FUNCTION lodge_private.on_entity_access_bundle_change()",
        "DROP TRIGGER IF EXISTS lodge_record_access ON network_graph_projection_edges",
        "CREATE TRIGGER lodge_record_access BEFORE INSERT OR UPDATE OF own_access_tuple_id, "
        "access_tuple_id, tenant_id, projection_id, relationship_id "
        "ON network_graph_projection_edges FOR EACH ROW "
        "EXECUTE FUNCTION public.lodge_projection_edge_access_guard()",
    ]
    return trigger_steps(statements)


def _policy_statements() -> list[str]:
    return [
        f"DROP POLICY IF EXISTS lodge_record_access ON {_BUNDLES}; "
        f"CREATE POLICY lodge_record_access ON {_BUNDLES} AS RESTRICTIVE FOR ALL "
        f"USING ({_TENANT} AND {_ROW_VISIBLE} AND {_RESOLVED}) "
        f"WITH CHECK ({_TENANT} AND {_ROW_VISIBLE})",
        f"DROP POLICY IF EXISTS lodge_access_record_hold ON {_BUNDLES}; "
        f"CREATE POLICY lodge_access_record_hold ON {_BUNDLES} AS RESTRICTIVE FOR SELECT "
        "USING (source_entity_id <> ALL (ARRAY(SELECT lodge_access_held_ids('entity'))))",
        f"DROP POLICY IF EXISTS lodge_access_refresh_barrier ON {_BUNDLES}; "
        f"CREATE POLICY lodge_access_refresh_barrier ON {_BUNDLES} AS RESTRICTIVE FOR SELECT "
        "USING (project_id <> ALL (ARRAY(SELECT lodge_pending_access_projects())))",
    ]


def _grant_statements() -> list[str]:
    return [
        "DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN "
        "GRANT EXECUTE ON FUNCTION public.lodge_access_governed_projects() TO lodge_app; "
        "GRANT EXECUTE ON FUNCTION public.lodge_bundled_relationship_requirement(uuid, uuid) "
        "TO lodge_app; "
        "END IF; END $grant$"
    ]


def _backfill(bind: sa.Connection) -> None:
    """Stamp existing bundles in short batches; the BEFORE trigger computes each stamp."""
    log = logging.getLogger("alembic.runtime.migration")
    cursor: tuple[str, str] | None = None
    processed = 0
    while True:
        rows = bind.execute(
            text(
                f"SELECT branch_scope_id, bundle_id FROM {_BUNDLES} "
                "WHERE NOT access_resolved AND (CAST(:scope AS uuid) IS NULL OR "
                "(branch_scope_id, bundle_id) > (CAST(:scope AS uuid), CAST(:bundle AS uuid))) "
                f"ORDER BY branch_scope_id, bundle_id LIMIT {_BATCH}"
            ),
            {"scope": cursor[0] if cursor else None, "bundle": cursor[1] if cursor else None},
        ).all()
        if not rows:
            break
        execute_with_lock_retries(
            op,
            [
                f"UPDATE {_BUNDLES} b SET access_resolved = b.access_resolved "
                "FROM unnest(CAST(ARRAY["
                + ",".join(f"'{scope}'" for scope, _ in rows)
                + "] AS uuid[]), CAST(ARRAY["
                + ",".join(f"'{bundle}'" for _, bundle in rows)
                + "] AS uuid[])) k(scope, bundle) "
                "WHERE b.branch_scope_id = k.scope AND b.bundle_id = k.bundle"
            ],
        )
        cursor = (str(rows[-1][0]), str(rows[-1][1]))
        processed += len(rows)
        log.info("Stamped access on %s relationship bundles", processed)


def upgrade() -> None:
    execute_with_lock_retries(op, [_sql()])
    execute_with_lock_retries(
        op,
        [
            f"ALTER TABLE {_BUNDLES} ADD COLUMN IF NOT EXISTS access_tuple_id uuid, "
            "ADD COLUMN IF NOT EXISTS access_tuple_ids uuid[], "
            "ADD COLUMN IF NOT EXISTS access_resolved boolean NOT NULL DEFAULT false",
            f"ALTER TABLE {_BUNDLES} DROP CONSTRAINT IF EXISTS {_SLOTS_CHECK}; "
            f"ALTER TABLE {_BUNDLES} ADD CONSTRAINT {_SLOTS_CHECK} "
            "CHECK (access_tuple_ids IS NULL OR cardinality(access_tuple_ids) = "
            "cardinality(relationship_ids)) NOT VALID",
        ],
    )
    execute_with_lock_retries(
        op,
        [f"ALTER TABLE {_BUNDLES} VALIDATE CONSTRAINT {_SLOTS_CHECK}"],
    )
    execute_with_lock_retries(op, _trigger_statements())
    execute_with_lock_retries(
        op,
        [
            edges_view_sql(),
            "ALTER VIEW ontology_relationship_edges SET (security_invoker = true)",
            evidence_view_sql(),
            "ALTER VIEW ontology_relationship_evidence SET (security_invoker = true)",
        ],
    )
    execute_with_lock_retries(op, [*_policy_statements(), *_grant_statements()])
    with op.get_context().autocommit_block():
        _backfill(op.get_bind())
    ensure_index_concurrently(
        op,
        index_name="ix_tabular_relationship_bundle_unresolved",
        table_name=_BUNDLES,
        columns=["project_id"],
        where=sa.text("NOT access_resolved"),
        expected_fragments=("(project_id)", "where (not access_resolved)"),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )
    ensure_index_concurrently(
        op,
        index_name="ix_network_graph_projection_edges_relationship",
        table_name="network_graph_projection_edges",
        columns=["relationship_id"],
        expected_fragments=("(relationship_id)",),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )


def downgrade() -> None:
    op.execute("LOCK TABLE access_tuples IN SHARE MODE")
    if op.get_bind().scalar(text("SELECT EXISTS (SELECT 1 FROM access_tuples)")):
        raise RuntimeError("cannot remove bundled relationship access while access tuples exist")
    op.execute("DROP INDEX IF EXISTS ix_network_graph_projection_edges_relationship")
    op.execute("DROP INDEX IF EXISTS ix_tabular_relationship_bundle_unresolved")
    for policy in (
        "lodge_access_refresh_barrier",
        "lodge_access_record_hold",
        "lodge_record_access",
    ):
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {_BUNDLES}")
    op.execute(
        import_module(
            "backend.migrations.versions.0537_chunked_relationship_bundles"
        )._RELATIONSHIP_EDGES_VIEW_SQL
    )
    op.execute(
        import_module(
            "backend.migrations.versions.0540_scoped_bundle_evidence_probe"
        ).RELATIONSHIP_EVIDENCE_VIEW_SQL
    )
    op.execute("ALTER VIEW ontology_relationship_edges SET (security_invoker = true)")
    op.execute("ALTER VIEW ontology_relationship_evidence SET (security_invoker = true)")
    op.execute(
        "CREATE OR REPLACE TRIGGER lodge_record_access BEFORE INSERT OR UPDATE OF "
        "own_access_tuple_id, access_tuple_id, tenant_id, projection_id, relationship_id "
        "ON network_graph_projection_edges FOR EACH ROW EXECUTE FUNCTION "
        "lodge_record_access_guard('network_graph_projections', 'projection_id', "
        "'entity_relationships', 'relationship_id')"
    )
    op.execute("DROP TRIGGER IF EXISTS lodge_bundle_access_endpoint_update ON entities")
    op.execute("DROP TRIGGER IF EXISTS lodge_bundle_access_endpoint_insert ON entities")
    for operation in ("insert", "update", "delete"):
        op.execute(f"DROP TRIGGER IF EXISTS lodge_bundle_access_{operation} ON {_BUNDLES}")
    op.execute(f"DROP TRIGGER IF EXISTS zz_lodge_bundle_access ON {_BUNDLES}")
    for operation in ("insert", "update", "delete"):
        op.execute(f"DROP TRIGGER IF EXISTS lodge_grant_inputs_{operation} ON {_BUNDLES}")
    # The shared input guard (0704b) only reaches its bundled branch through
    # the bundle triggers dropped above, so it stays as installed.
    source = Path(__file__).parents[1] / "sql" / "0690_access_requirement_contributions.sql"
    text_source = source.read_text()
    begin = text_source.index("CREATE FUNCTION lodge_recompute_access_requirement(")
    end = text_source.index("$fn$;", begin) + len("$fn$;")
    op.execute(text_source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1))
    for signature in (
        "lodge_private.on_bundle_relationship_change()",
        "public.lodge_projection_edge_access_guard()",
        "lodge_private.set_bundled_relationship_requirement(uuid, uuid, uuid)",
        "lodge_private.apply_bundle_access_queue()",
        "lodge_private.restamp_bundle_access(uuid, uuid[], uuid[], uuid[])",
        "public.lodge_bundled_relationship_requirement(uuid, uuid)",
        "lodge_private.on_entity_access_bundle_change()",
        "lodge_private.on_entity_insert_bundle_access()",
        "lodge_private.queue_bundle_access(uuid, uuid[], uuid[], uuid[])",
        "lodge_private.stamp_bundle_access()",
        "lodge_private.bundle_access_slots(uuid, uuid, uuid[], uuid[])",
        "public.lodge_access_governed_projects()",
        "lodge_private.bundled_input_rows_sql(text)",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute("DROP TABLE IF EXISTS lodge_private.bundle_access_queue_marker")
    op.execute("DROP TABLE IF EXISTS lodge_private.bundle_access_queue")
    op.execute("DROP TABLE IF EXISTS lodge_private.bundled_relationship_access")
    op.execute(
        f"ALTER TABLE {_BUNDLES} DROP CONSTRAINT IF EXISTS {_SLOTS_CHECK}, "
        "DROP COLUMN IF EXISTS access_resolved, DROP COLUMN IF EXISTS access_tuple_ids, "
        "DROP COLUMN IF EXISTS access_tuple_id"
    )
