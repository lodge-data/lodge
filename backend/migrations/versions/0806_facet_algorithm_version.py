"""Fence facet counts produced before retired-record and cursor fixes."""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0806"
down_revision = "0805"
branch_labels = None
depends_on = None

_TABLE = "ontology_property_facet_summary"
_INDEX = "ix_ontology_prop_facet_summary_old_version"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        f"ALTER TABLE {_TABLE} ADD COLUMN IF NOT EXISTS "
        "algorithm_version integer NOT NULL DEFAULT 1"
    )
    op.execute("""
        CREATE OR REPLACE FUNCTION public.lodge_facet_version_on_publish()
        RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, public AS $fn$
        BEGIN
          IF current_setting('lodge.facet_write_version', true) IS DISTINCT FROM '2' THEN
            NEW.algorithm_version := 1;
          END IF;
          RETURN NEW;
        END
        $fn$
    """)
    op.execute(f"DROP TRIGGER IF EXISTS lodge_facet_version_on_publish ON {_TABLE}")
    op.execute(f"""
        CREATE TRIGGER lodge_facet_version_on_publish
        BEFORE UPDATE OF computed_at ON {_TABLE}
        FOR EACH ROW EXECUTE FUNCTION public.lodge_facet_version_on_publish()
    """)
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name=_TABLE,
        columns=["project_id"],
        where=sa.text("algorithm_version < 2"),
        expected_fragments=("using btree (project_id)", "where (algorithm_version < 2)"),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"DROP TRIGGER IF EXISTS lodge_facet_version_on_publish ON {_TABLE}")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_facet_version_on_publish()")
    op.execute(f"ALTER TABLE {_TABLE} DROP COLUMN IF EXISTS algorithm_version")
