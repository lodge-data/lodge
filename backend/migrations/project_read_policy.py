"""The project-read policy every record table with a project column carries.

``lodge_record_access`` decides a row from the tenant and the record's access
tuple. This second restrictive policy adds the project: a caller sees a row of
a project only when it can read that project. It is a policy of its own so a
later migration that replaces ``lodge_record_access`` cannot drop it, and a new
record table gets it from ``create_statement`` in the migration that creates
the table.

The condition reads the caller's projects through ``ARRAY(...)``, an InitPlan
built once per statement, never ``project_id IN (SELECT ...)``, which the
planner hashes on every rescan (see ``CALLER_PROJECT_MATCH_SQL``).

Two ways to read a project:

* the project is in ``principal_readable_projects`` for the caller: membership,
  group membership, a tenant-wide role, ownership or tenant administration;
* the project is the one the caller's transaction names in
  ``lodge.viewer_project_id``: the app a viewer opened or the view-as session
  the request runs in, which hold no membership;
* the project is a source project of the publication the transaction names in
  ``lodge.viewer_publication_id``, which its owners approved and whose
  publisher still reads (``lodge_viewer_source_projects()``, revision 0824);

A guest or an anonymous app reader whose transaction names no project reads
nothing. Every request through a published app, every embed token and every restored
viewer analysis names its project, and a queued job never restores a guest or app
principal.

A tenant capability receipt (``lodge_tenant_read_projects()``) adds the projects of
one tenant to the same array for the transaction that registered it.
"""

from __future__ import annotations

POLICY_NAME = "lodge_project_read"

# One array, so the policy is a single InitPlan filter. It is written ``(...) IS TRUE`` so
# the planner treats it as a filter on rows an index scan already found and never picks
# another index for the sake of the project (a plan test pins this). The array holds the
# caller's readable projects, the projects a tenant capability receipt of this transaction
# opens (see 0818_tenant_capability_read.sql), the approved source projects of the
# publication the transaction names in ``lodge.viewer_publication_id`` (see
# 0824_publication_source_projects.sql, empty for every other caller), and the one project
# the transaction names in ``lodge.viewer_project_id`` (NULL when it names none, which
# matches nothing).
_VIEWER_PROJECT = "NULLIF(current_setting('lodge.viewer_project_id', true), '')::uuid"
_SOURCES = (
    "UNION ALL SELECT source.project_id "
    "FROM public.lodge_viewer_source_projects() AS source(project_id) "
)


def readable_projects_array(*, sources: bool = True) -> str:
    """The caller's readable projects as one ``ARRAY(...)`` InitPlan expression."""
    return (
        "ARRAY(SELECT readable.project_id "
        "FROM public.principal_readable_projects readable "
        "UNION ALL SELECT receipt.project_id FROM public.lodge_tenant_read_projects() "
        "AS receipt(project_id) "
        f"{_SOURCES if sources else ''}"
        f"UNION ALL SELECT {_VIEWER_PROJECT})"
    )


def _readable(*, sources: bool) -> str:
    return f"project_id = ANY ({readable_projects_array(sources=sources)})"


#: Record tables whose ``project_id`` is nullable: a row with no project (a
#: personal file, an unfiled document) stays governed by its own policies.
NULLABLE_PROJECT_TABLES = frozenset(
    {"asset_versions", "datatable_schema_snapshots", "documents", "files", "workspace_snapshots"}
)

#: Record tables with no project column are read through the parent that carries
#: their project, as (foreign key column, parent table). The parent's own
#: policies, this one included, decide which parents are visible. There are two
#: shapes, chosen by the parent's size.
#:
#: Small parents (a few dozen projections or workspaces, a few hundred documents):
#: the child holds ``fk = ANY (ARRAY(SELECT parent.id FROM parent))``. The
#: subquery is uncorrelated, so it runs once per statement as an InitPlan and
#: costs no probe per child row. A per-row probe measured 3.2x slower reading the
#: edges of one projection (2M edges) and 2.6x slower joining nodes to entities,
#: and its cost estimate flipped the planner to worse scans.
CHILD_TABLES_BY_PARENT_ARRAY = {
    "document_chunks": ("document_id", "documents"),
    "document_elements": ("document_id", "documents"),
    "network_graph_projection_edges": ("projection_id", "network_graph_projections"),
    "network_graph_projection_nodes": ("projection_id", "network_graph_projections"),
    "network_workspace_entities": ("workspace_id", "network_workspaces"),
}
#: Large parents: ``entities`` has millions of rows, so an array of every visible
#: id does not fit, and the child holds one primary-key probe of its parent per
#: row. Measured on 2M cache rows: reading a 1000-entity batch is within noise,
#: and a whole-project read costs up to 1.6x, which the cache's existing
#: property-mirror policy already dominates.
CHILD_TABLES_BY_PROBE = {
    "entity_timeseries_cache": ("entity_id", "entities"),
}
CHILD_TABLES = {**CHILD_TABLES_BY_PARENT_ARRAY, **CHILD_TABLES_BY_PROBE}


#: Frozen inventory at revision 0818. A record table created later installs the
#: policy in its own migration, and the access contract checks the live schema.
RECORD_TABLES = (
    "app_workspaces",
    "collab_documents",
    "connector_configs",
    "conversations",
    "data_tables",
    "document_workspaces",
    "entities",
    "entity_brief_snapshots",
    "entity_embeddings",
    "entity_geo_positions",
    "entity_identifier_claims",
    "entity_profiles",
    "entity_relationships",
    "entity_search_terms",
    "entity_timeseries_observations",
    "managed_pipeline_definitions",
    "model_assets",
    "network_graph_projections",
    "network_mappings",
    "network_workspaces",
    "ontology_operation_input_snapshots",
    "ontology_operation_runs",
    "ontology_property_provenance",
    "ontology_property_values",
    "ontology_workspaces",
    "published_datasets",
    "spreadsheet_workspaces",
    "tabular_ontology_mappings",
    "tabular_relationship_bundles",
    "transforms",
    "video_workspaces",
    "videos",
    "web_corpora",
    "asset_versions",
    "datatable_schema_snapshots",
    "documents",
    "files",
    "workspace_snapshots",
    "entity_tombstones",
    *CHILD_TABLES,
)


def condition(table: str, *, sources: bool = True) -> str:
    """The policy expression for ``table``.

    ``sources=False`` is the expression revision 0818 installed, before
    publications could declare source projects.
    """
    if table in CHILD_TABLES_BY_PARENT_ARRAY:
        column, parent = CHILD_TABLES_BY_PARENT_ARRAY[table]
        return f"{column} = ANY (ARRAY(SELECT parent.id FROM public.{parent} parent))"
    if table in CHILD_TABLES_BY_PROBE:
        column, parent = CHILD_TABLES_BY_PROBE[table]
        return (
            f"((SELECT true FROM public.{parent} parent "
            f"WHERE parent.id = {table}.{column}) IS TRUE)"
        )
    allowed = f"(({_readable(sources=sources)}) IS TRUE)"
    if table in NULLABLE_PROJECT_TABLES:
        return f"(project_id IS NULL OR {allowed})"
    return allowed


def create_statement(table: str, *, sources: bool = True) -> str:
    """Install the policy on ``table`` unless it already carries it."""
    expression = condition(table, sources=sources)
    return (
        "DO $block$ BEGIN "
        "IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public' "
        f"AND tablename = '{table}' AND policyname = '{POLICY_NAME}') THEN "
        f"CREATE POLICY {POLICY_NAME} ON {table} AS RESTRICTIVE FOR ALL "
        f"USING ({expression}) WITH CHECK ({expression}); "
        "END IF; END $block$"
    )


def alter_statement(table: str, *, sources: bool = True) -> str:
    """Replace the installed policy of ``table`` in one step, with no moment without it."""
    expression = condition(table, sources=sources)
    return f"ALTER POLICY {POLICY_NAME} ON {table} USING ({expression}) WITH CHECK ({expression})"


def drop_statement(table: str) -> str:
    return f"DROP POLICY IF EXISTS {POLICY_NAME} ON {table}"
