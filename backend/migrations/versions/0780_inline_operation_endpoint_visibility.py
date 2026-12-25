"""Also check pipeline and ontology-operation lineage endpoints inline.

0779 inlined entity and datatable endpoints in ``lodge_endpoint_access``.
Pipeline runs (``workflow_automation``) and ontology operations are the other
high-volume edge kinds: each run records its own edge, so a table with
many run edges still paid the per-row function. With their checks inline the
scan is much cheaper and planning grows only slightly. Together these four kinds
are nearly all edges; every other kind keeps ``lodge_asset_endpoint_visible``.
"""

from importlib import import_module

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0780"
down_revision = "0779"
branch_labels = None
depends_on = None

_PREVIOUS = import_module("backend.migrations.versions.0779_inline_lineage_endpoint_visibility")

#: Each kind's table, as ``lodge_asset_endpoint_visible`` resolves it.
INLINE_ENDPOINT_TABLES = {
    "entity": "entities",
    "datatable": "data_tables",
    "workflow_automation": "managed_pipeline_definitions",
    "ontology_operation": "ontology_operation_runs",
}


def _inline_endpoint(kind: str, identity: str) -> str:
    arms = " ".join(
        f"WHEN '{endpoint}' THEN EXISTS "
        f"(SELECT 1 FROM public.{table} endpoint WHERE endpoint.id = {identity})"
        for endpoint, table in INLINE_ENDPOINT_TABLES.items()
    )
    return f"CASE {kind} {arms} ELSE lodge_asset_endpoint_visible({kind}, {identity}) END"


def upgrade() -> None:
    execute_with_lock_retries(op, [_PREVIOUS._alter_policy(_inline_endpoint)])


def downgrade() -> None:
    execute_with_lock_retries(op, [_PREVIOUS._alter_policy(_PREVIOUS._inline_endpoint)])
