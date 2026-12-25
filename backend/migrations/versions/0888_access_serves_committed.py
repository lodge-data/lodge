"""Access keeps serving its last committed result while it is recomputed.

Three mechanisms hid data that was already correctly visible whenever access
was being recomputed, and each one stopped work across a whole project:

- The refresh barrier (0693, 0823) hid every governed table in a project while
  any classification rule was being applied or any dependent scan was open. A
  relationship write that a "follows their athlete" rule reads opens a scan,
  so in a large project ordinary pipeline writes and merges blanked the
  Data Map, failed pipeline steps with 55000 and stalled "View as" for minutes
  at a time.
- The same pending check refused operations (``lodge_denied_access_operations``,
  ``assert_complete_access_operations``) on every record a pending rule
  covers, so a pipeline could not stamp its outputs until the project settled.
- The shared graph cache (``lodge_network_binary_open_members``) treated every
  record as restricted while any rule was pending, so graphs fell back to slow
  per-reader reads project-wide.
- A data write that a grant rule reads deleted that rule's grants for every
  person in the project, so each person lost every record those keys opened
  until the principal refresh rebuilt them.

Now each record keeps the requirement it last committed, and each person
keeps the grants they last committed, until the recomputation commits the new
result. A rule apply already runs in one transaction, so readers move from the
old result to the new one atomically. The cost is a short window in which a
narrowing change (an edited rule, a removed relationship) has not reached
readers yet. Removing a person, a group or an input approval still revokes at
once, because those are direct deletes, not recomputations.

Record holds stay: a new record, or one whose own rule inputs changed, is
hidden from other transactions until it is classified, so its new values never
show under a requirement computed from its old ones. Dependent scans stop
holding the records they reach (``dependent_scans.py``); they only queue them.

Revision ID: 0888_access_serves_committed
Revises: 0887_audit_log_chain_guard
"""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, Rx, apply

revision = "0888_access_serves_committed"
down_revision = "0887_audit_log_chain_guard"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"

# Tables that carry the barrier policy in every database at 0887. 0693 also put
# it on each pgvector collection table that exists (``vector_access_collections``),
# and those exist only where pgvector is installed.
_BARRIER_TABLES = (
    "app_workspaces", "asset_versions", "collab_documents", "connector_configs",
    "conversations", "data_tables", "datatable_schema_snapshots", "document_workspaces",
    "documents", "entities", "entity_brief_snapshots", "entity_embeddings",
    "entity_geo_positions", "entity_identifier_claims", "entity_profiles",
    "entity_relationships", "entity_search_terms", "entity_timeseries_observations",
    "files", "managed_pipeline_definitions", "model_assets", "network_graph_projections",
    "network_mappings", "network_workspaces", "ontology_operation_input_snapshots",
    "ontology_operation_runs", "ontology_property_provenance", "ontology_property_values",
    "ontology_workspaces", "published_datasets", "spreadsheet_workspaces",
    "tabular_ontology_mappings", "tabular_relationship_bundles", "transforms",
    "video_workspaces", "videos", "web_corpora", "workspace_snapshots",
)  # fmt: skip
_BARRIER = "project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects()))"
_BARRIERED = (
    "SELECT polrelid::regclass::text FROM pg_policy "
    "WHERE polname = 'lodge_access_refresh_barrier' ORDER BY 1"
)
_VECTOR_TABLES = (
    "SELECT table_name FROM public.vector_access_collections "
    "WHERE to_regclass('public.' || quote_ident(table_name)) IS NOT NULL ORDER BY 1"
)

# Definers that inline the read policies carry the barrier as one clause
# after each record-hold clause.
_HELD = r"(AND\s+(\"?\w+\"?)\.id <> ALL \(ARRAY\(SELECT public\.lodge_access_held_ids\('\w+'\)\)\))"
_PENDING = (
    r"\s+AND\s+\"?\w+\"?\.project_id <> ALL "
    r"\(ARRAY\(SELECT public\.lodge_pending_access_projects\(\)\)\)"
)
_INLINED = {
    "lodge_private.tenant_asset_inventory(boolean,uuid,uuid[])": 15,
    "public.lodge_admin_storage_footprint()": 4,
    "public.lodge_graph_input_complete(uuid,uuid[],uuid[],text,text[],text[],uuid)": 1,
}

_OPEN_MEMBERS = "public.lodge_network_binary_open_members(uuid,text)"
_OPEN_MEMBERS_PENDING = Edit(
    "IF projection_row.id IS NULL OR lodge_private.network_binary_pending("
    "projection_row.project_id,p_kind) THEN RETURN; END IF;",
    "IF projection_row.id IS NULL THEN RETURN; END IF;",
)

_READ_INPUTS = "public.lodge_entity_read_inputs()"
_READ_INPUTS_PENDING = Edit(
    "ARRAY(SELECT public.lodge_access_held_ids('entity')),\n"
    "        ARRAY(SELECT public.lodge_pending_access_projects()))"
    "::public.lodge_entity_read_inputs;",
    "ARRAY(SELECT public.lodge_access_held_ids('entity')))::public.lodge_entity_read_inputs;",
)
_ENDPOINTS = (
    "public.lodge_link_endpoints_known(uuid,uuid,uuid,uuid,boolean,public.lodge_entity_read_inputs)"
)
_ENDPOINTS_PENDING = Edit(
    "OR (endpoint <> ALL (p_inputs.held)) IS NOT TRUE\n"
    "           OR (found_project <> ALL (p_inputs.pending)) IS NOT TRUE THEN",
    "OR (endpoint <> ALL (p_inputs.held)) IS NOT TRUE THEN",
)


def _patch(signature: str, *edits: Edit | Rx) -> None:
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": signature},
    )
    op.execute(apply(signature, definition, edits))


def _reverse(edit: Edit) -> Edit:
    return Edit(edit.new, edit.old, edit.count)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in op.get_bind().execute(text(_BARRIERED)).scalars().all():
        op.execute(f"DROP POLICY lodge_access_refresh_barrier ON {table}")
    for signature, count in _INLINED.items():
        _patch(signature, Rx(_PENDING, "", count))
    _patch(_ENDPOINTS, _ENDPOINTS_PENDING)
    _patch(_OPEN_MEMBERS, _OPEN_MEMBERS_PENDING)
    op.execute("ALTER TYPE public.lodge_entity_read_inputs DROP ATTRIBUTE pending")
    _patch(_READ_INPUTS, _READ_INPUTS_PENDING)
    op.execute((_SQL / "0888_access_serves_committed.sql").read_text())
    op.execute("DROP FUNCTION public.lodge_pending_access_projects()")
    op.execute("DROP FUNCTION lodge_private.network_binary_pending(uuid,text)")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0888_access_serves_committed.down.sql").read_text())
    op.execute("REVOKE ALL ON FUNCTION public.lodge_pending_access_projects() FROM PUBLIC")
    op.execute(
        "DO $grants$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN "
        "GRANT EXECUTE ON FUNCTION public.lodge_pending_access_projects() TO lodge_app; "
        "END IF; END $grants$"
    )
    op.execute("ALTER TYPE public.lodge_entity_read_inputs ADD ATTRIBUTE pending uuid[]")
    _patch(_READ_INPUTS, _reverse(_READ_INPUTS_PENDING))
    _patch(_ENDPOINTS, _reverse(_ENDPOINTS_PENDING))
    _patch(_OPEN_MEMBERS, _reverse(_OPEN_MEMBERS_PENDING))
    for signature, count in _INLINED.items():
        _patch(signature, Rx(_HELD, r"\1 AND \2." + _BARRIER, count))
    quote = op.get_bind().dialect.identifier_preparer.quote
    vector_tables = op.get_bind().execute(text(_VECTOR_TABLES)).scalars().all()
    for table in (*_BARRIER_TABLES, *(quote(name) for name in vector_tables)):
        op.execute(
            f"CREATE POLICY lodge_access_refresh_barrier ON public.{table} "
            f"AS RESTRICTIVE FOR SELECT USING ({_BARRIER})"
        )
