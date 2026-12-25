"""Also check file, transform and connector lineage endpoints inline.

0779 and 0780 inlined entity, datatable, pipeline and ontology-operation
endpoints in ``lodge_endpoint_access``. A synced source's upstream chain is
mostly the other three: pipeline runs into transforms and connectors, and
files into tables and other files. Each of those rows still paid
``lodge_asset_endpoint_visible`` for its file, transform or connector end, far
more than the inline check costs. One record's full upstream walk can read
thousands of such rows twice, past every public app's statement budget. Every other kind keeps the
function, which still decides with the endpoint's own invoker RLS.
"""

from importlib import import_module

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0901_inline_source_endpoints"
down_revision = "0900_materialization_contention"
branch_labels = None
depends_on = None

_FIRST = import_module("backend.migrations.versions.0779_inline_lineage_endpoint_visibility")
_PREVIOUS = import_module("backend.migrations.versions.0780_inline_operation_endpoint_visibility")

#: Each kind's table, as ``lodge_asset_endpoint_visible`` resolves it.
INLINE_ENDPOINT_TABLES = {
    **_PREVIOUS.INLINE_ENDPOINT_TABLES,
    "file": "files",
    "transform": "transforms",
    "connector": "connector_configs",
}


def _inline_endpoint(kind: str, identity: str) -> str:
    arms = " ".join(
        f"WHEN '{endpoint}' THEN EXISTS "
        f"(SELECT 1 FROM public.{table} endpoint WHERE endpoint.id = {identity})"
        for endpoint, table in INLINE_ENDPOINT_TABLES.items()
    )
    return f"CASE {kind} {arms} ELSE lodge_asset_endpoint_visible({kind}, {identity}) END"


def upgrade() -> None:
    execute_with_lock_retries(op, [_FIRST._alter_policy(_inline_endpoint)])


def downgrade() -> None:
    execute_with_lock_retries(op, [_FIRST._alter_policy(_PREVIOUS._inline_endpoint)])
