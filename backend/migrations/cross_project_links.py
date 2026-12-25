"""Frozen SQL of revision 0840 (cross-project links).

The migration file orchestrates the steps. This module renders what they run: the
SQL files under ``sql/0840_*`` with their placeholders filled, the restrictive
policies, and the edits of four live functions that 0840 extends.

Policy shapes follow ``project_read_policy``: a caller's readable projects are one
``ARRAY(...)`` InitPlan, compared as ``(... = ANY (...)) IS TRUE`` so the planner
treats the project as a filter on rows an index scan already found.
"""

from __future__ import annotations

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.migrations.project_read_policy import readable_projects_array

SQL_DIR = Path(__file__).parent / "sql"

EDGES = "entity_relationships"
TYPES = "relationship_type_definitions"
PROJECTION_EDGES = "network_graph_projection_edges"
PROJECTION_NODES = "network_graph_projection_nodes"
PROJECTION_RUNS = "ontology_projection_runs"
EDGE_POLICY = "lodge_relationship_endpoint_read"
NODE_POLICY = "lodge_projection_node_foreign_read"
CHILD_POLICY = "lodge_relationship_parent_read"

STAMP_FUNCTION = "lodge_private.stamp_relationship_endpoint_projects()"
STAMP_TRIGGER = "lodge_relationship_endpoint_projects"
RUN_STAMP_FUNCTION = "lodge_private.stamp_manual_relationship_run_projects()"
RUN_STAMP_TRIGGER = "lodge_manual_relationship_run_projects"
TYPE_CHECK_FUNCTION = "lodge_private.check_relationship_type_projects()"
TYPE_CHECK_TRIGGER = "lodge_relationship_type_projects"
NODE_STAMP_FUNCTION = "lodge_private.stamp_projection_node_project()"
NODE_STAMP_TRIGGER = "lodge_projection_node_project"
CHILD_REGISTER_FUNCTION = "lodge_private.register_child_cross_project_endpoints()"
CHILD_REGISTER_TRIGGER = "lodge_child_cross_project_endpoints"
#: The projection-edge access guard copies the endpoint stamps from the relationship, so
#: its trigger fires on the stamp columns too: an update cannot clear them.
GUARD_TRIGGER_COLUMNS = (
    "own_access_tuple_id, access_tuple_id, tenant_id, projection_id, relationship_id"
)
GUARD_STAMPED_COLUMNS = f"{GUARD_TRIGGER_COLUMNS}, from_entity_project_id, to_entity_project_id"
PRESENCE_TABLE = "lodge_private.cross_project_link_projects"
#: Functions the child-record policies call for rows of linking projects only, dropped
#: after those policies on downgrade.
POLICY_FUNCTIONS = (
    "public.lodge_relationship_child_known(uuid,uuid,uuid[],lodge_entity_read_inputs)",
    "public.lodge_relationship_child_visible(uuid,uuid,uuid[])",
    "public.lodge_relationship_child_reach(uuid,uuid,uuid[])",
    "public.lodge_link_endpoints_known(uuid,uuid,uuid,uuid,boolean,lodge_entity_read_inputs)",
    "public.lodge_link_endpoints_visible(uuid,uuid,uuid,uuid,boolean)",
    "public.lodge_entity_read_inputs()",
)
#: The composite the entity-read inputs travel in, dropped after its functions.
ENTITY_READ_INPUTS_TYPE = "public.lodge_entity_read_inputs"

#: Definer functions 0840 creates, as ``regprocedure`` signatures.
DEFINER_FUNCTIONS = (
    "public.lodge_inbound_link_projects(uuid)",
    "public.lodge_inbound_link_entities(uuid[])",
    "public.lodge_inbound_linked_entities(uuid,uuid[])",
    "public.lodge_entity_type_dependents(uuid,text)",
    "public.lodge_project_has_cross_project_links(uuid)",
    "public.lodge_cross_project_link_projects()",
    "public.lodge_network_graph_foreign_digest(uuid,uuid)",
    "public.lodge_relationship_child_reach(uuid,uuid,uuid[])",
    "public.lodge_relationship_child_known(uuid,uuid,uuid[],lodge_entity_read_inputs)",
    "public.lodge_link_endpoints_known(uuid,uuid,uuid,uuid,boolean,lodge_entity_read_inputs)",
)

INDEXES = {
    "ix_entity_relationships_foreign_links": (
        EDGES,
        "(project_id, id) WHERE from_entity_project_id IS NOT NULL "
        "OR to_entity_project_id IS NOT NULL",
    ),
    "ix_entity_relationships_from_project": (
        EDGES,
        "(from_entity_project_id, project_id) WHERE from_entity_project_id IS NOT NULL",
    ),
    "ix_entity_relationships_to_project": (
        EDGES,
        "(to_entity_project_id, project_id) WHERE to_entity_project_id IS NOT NULL",
    ),
    "ix_network_graph_projection_nodes_foreign": (
        PROJECTION_NODES,
        "(projection_id) WHERE entity_project_id IS NOT NULL",
    ),
}

CONTRIBUTIONS = "ontology_relationship_contributions"
_LOCATORS = "evidence_locator, source_locator, polarity, projector_id"
_BOUND = "WHERE status = 'active' AND relationship_id IS NOT NULL"
#: Covering indexes of contributions that project-scale audits read index-only. The
#: child policy reads the endpoint columns, so each is rebuilt with them included:
#: replaced name -> (replacement name, replaced definition, replacement definition).
COVERING_SWAPS = {
    "ix_rel_contrib_project_tenant_status_rel": (
        "ix_rel_contrib_status_rel_endpoints",
        f"(project_id, tenant_id, status, relationship_id) INCLUDE ({_LOCATORS})",
        "(project_id, tenant_id, status, relationship_id) "
        f"INCLUDE ({_LOCATORS}, from_entity_id, to_entity_id)",
    ),
    "ix_rel_contrib_active_bound_integrity": (
        "ix_rel_contrib_active_bound_endpoints",
        f"(project_id, tenant_id, relationship_id) {_BOUND}",
        f"(project_id, tenant_id, relationship_id) INCLUDE (from_entity_id, to_entity_id) {_BOUND}",
    ),
}

TYPE_CONSTRAINTS = {
    "fk_relationship_type_def_from_project": (
        "FOREIGN KEY (from_type_project_id) REFERENCES projects (id) ON DELETE RESTRICT"
    ),
    "fk_relationship_type_def_to_project": (
        "FOREIGN KEY (to_type_project_id) REFERENCES projects (id) ON DELETE RESTRICT"
    ),
    "ck_relationship_type_def_foreign_from": (
        "CHECK (from_type_project_id IS NULL OR from_type_project_id <> project_id)"
    ),
    "ck_relationship_type_def_foreign_to": (
        "CHECK (to_type_project_id IS NULL OR to_type_project_id <> project_id)"
    ),
}

# Child records of a relationship, by the parent their relationship_id names. Tables
# that carry lodge_project_read already have the project condition; the others get it
# here. entity_restricted_properties is read only through its entity or relationship
# (lodge_property_read), which already applies project read.
_PROJECT_GOVERNED_CHILDREN = frozenset(
    {"ontology_property_values", "ontology_property_provenance", "entity_restricted_properties"}
)
CHILD_ENDPOINT_COLUMNS = {
    "ontology_graph_fact_proposals": ("from_entity_id", "to_entity_id", "target_entity_id"),
    "ontology_relationship_contributions": ("from_entity_id", "to_entity_id"),
    "tabular_materialization_run_relationship_observations": (
        "source_entity_id",
        "target_entity_id",
    ),
}
CHILD_TABLES = (
    "entity_document_contributions",
    "entity_tabular_contributions",
    "ontology_property_provenance",
    "ontology_property_values",
    "ontology_graph_fact_proposals",
    "ontology_relationship_contributions",
    "tabular_materialization_run_relationship_observations",
    "entity_restricted_properties",
)

# These functions run as the table owner, so the normal RLS policy on
# principal_readable_projects does not filter rows for the caller. Apply that policy
# explicitly while keeping the viewer and tenant-receipt paths of project read.
_READABLE_SCAN = "FROM public.principal_readable_projects readable "
_READABLE_POLICY = readable_projects_array()
if _READABLE_POLICY.count(_READABLE_SCAN) != 1:
    raise RuntimeError("project-read policy has an unexpected principal scan")
READABLE_PROJECTS = _READABLE_POLICY.replace(
    _READABLE_SCAN,
    "FROM public.principal_readable_projects readable "
    "WHERE readable.principal_kind = current_setting('lodge.principal_kind', true) "
    "AND readable.principal_id = current_setting('lodge.principal_id', true) ",
)
# System workers use the owner connection without a principal. Check the invoker's
# role, not current_user, which is the definer inside these functions.
PRIVILEGED_INVOKER = """EXISTS (
    SELECT 1 FROM pg_catalog.pg_roles actor
    JOIN pg_catalog.pg_class rel ON rel.oid = 'public.entity_relationships'::regclass
    WHERE actor.rolname = COALESCE(NULLIF(current_setting('role', true), 'none'), session_user)
      AND (actor.rolsuper OR actor.rolbypassrls OR pg_has_role(actor.oid, rel.relowner, 'USAGE'))
      AND COALESCE(current_setting('lodge.principal_kind', true), '') = ''
      AND COALESCE(current_setting('lodge.principal_id', true), '') = ''
)"""


def sql_file(name: str) -> str:
    """A 0840 SQL file with its placeholders filled."""

    return (
        (SQL_DIR / name)
        .read_text()
        .replace("__PRIVILEGED__", PRIVILEGED_INVOKER)
        .replace("__READABLE__", READABLE_PROJECTS)
        .replace("__CALLER_READABLE__", readable_projects_array())
        .replace("__MAIN_OWNED__", main_owned_sql("m", table=EDGES))
        .replace("__MAIN_OWNED_ENTITY__", main_owned_sql("owned", table="entities"))
    )


def _readable_test(column: str) -> str:
    return f"(({column} = ANY ({readable_projects_array()})) IS TRUE)"


# What the entity read policies compare an entity against, one InitPlan per statement.
_ENTITY_READ_INPUTS = "(SELECT public.lodge_entity_read_inputs())"


def _endpoints_visible(sides: str, require: str = "false") -> str:
    """Rule 7 for one row: decided from columns, through row security when undecided.

    ``require`` is a SQL condition under which a missing entity id hides the row.
    """

    return (
        f"COALESCE(public.lodge_link_endpoints_known({sides}, {require}, {_ENTITY_READ_INPUTS}), "
        f"public.lodge_link_endpoints_visible({sides}, {require}))"
    )


def edge_policy_expression(table: str) -> str:
    """Rule 7 on an edge: a foreign endpoint's project is readable and the entity visible.

    A same-project edge (both stamps NULL) stops at the first arm and calls nothing. A
    stamped edge calls ``lodge_link_endpoints_known`` once, with only its foreign
    endpoints named.
    """

    sides = ", ".join(
        f"{table}.{prefix}_entity_project_id, CASE WHEN {table}.{prefix}_entity_project_id "
        f"IS NOT NULL THEN {table}.{prefix}_entity_id END"
        for prefix in ("from", "to")
    )
    return (
        "((from_entity_project_id IS NULL AND to_entity_project_id IS NULL) "
        f"OR {_endpoints_visible(sides)})"
    )


def node_policy_expression() -> str:
    sides = (
        f"{PROJECTION_NODES}.entity_project_id, {PROJECTION_NODES}.entity_id, "
        "NULL::uuid, NULL::uuid"
    )
    return f"(entity_project_id IS NULL OR {_endpoints_visible(sides)})"


def manual_run_policy_expression() -> str:
    """A run's stamps name readable projects; a manual run's two entities are visible."""

    manual = f"{PROJECTION_RUNS}.trigger_kind = 'manual_relationship_create'"
    sides = ", ".join(
        f"{PROJECTION_RUNS}.{prefix}_entity_project_id, CASE WHEN {manual} THEN "
        f"({PROJECTION_RUNS}.metadata_json->>'{prefix}_entity_id')::uuid END"
        for prefix in ("from", "to")
    )
    plain = (
        "(from_entity_project_id IS NULL AND to_entity_project_id IS NULL "
        "AND trigger_kind <> 'manual_relationship_create')"
    )
    return f"({plain} OR {_endpoints_visible(sides, manual)})"


def child_policy_expression(table: str) -> str:
    """A child record of a linking project follows its relationship (rule 7).

    A row of a project that has never written a cross-project edge is decided by the
    first arm, one comparison against the per-statement list of linking projects. The
    second arm calls plpgsql, which the planner cannot inline, so such a read plans
    and runs as it did before cross-project links. A row of a linking project is
    decided by ``lodge_relationship_child_known`` from primary-key lookups: the
    endpoints of its stamped relationship and its own endpoints of other projects must
    be visible to the caller.
    """

    linking = (
        "ARRAY(SELECT linking.project_id "
        "FROM public.lodge_cross_project_link_projects() AS linking(project_id))"
    )
    project = f"{table}.project_id"
    columns = CHILD_ENDPOINT_COLUMNS.get(table, ())
    endpoints = "ARRAY[" + ", ".join(f"{table}.{column}" for column in columns) + "]::uuid[]"
    relationship = f"{table}.relationship_id"
    arguments = f"{project}, {relationship}, {endpoints}"
    follows = (
        f"(({project} <> ALL ({linking})) IS TRUE OR COALESCE("
        f"public.lodge_relationship_child_known({arguments}, {_ENTITY_READ_INPUTS}), "
        f"public.lodge_relationship_child_visible({arguments})))"
    )
    if table not in _PROJECT_GOVERNED_CHILDREN:
        return f"{follows} AND {_readable_test(project)}"
    return follows


def policy_step(table: str, name: str, expression: str, *, command: str = "ALL") -> str:
    check = f" WITH CHECK ({expression})" if command == "ALL" else ""
    return (
        "DO $step$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = "
        f"'public' AND tablename = '{table}' AND policyname = '{name}') THEN "
        f"CREATE POLICY {name} ON {table} AS RESTRICTIVE FOR {command} "
        f"USING ({expression}){check}; END IF; END $step$"
    )


def guard_trigger(columns: str) -> str:
    """The projection-edge access guard's trigger, firing on ``columns``."""

    return (
        f"CREATE OR REPLACE TRIGGER lodge_record_access BEFORE INSERT OR UPDATE OF {columns} "
        f"ON {PROJECTION_EDGES} FOR EACH ROW EXECUTE FUNCTION {GUARD}"
    )


def child_register_trigger(table: str) -> str:
    columns = ", ".join(("project_id", *CHILD_ENDPOINT_COLUMNS[table]))
    return (
        f"CREATE OR REPLACE TRIGGER {CHILD_REGISTER_TRIGGER} BEFORE INSERT OR UPDATE OF "
        f"{columns} ON {table} FOR EACH ROW EXECUTE FUNCTION {CHILD_REGISTER_FUNCTION}"
    )


def child_policy_step(table: str) -> str:
    return policy_step(table, CHILD_POLICY, child_policy_expression(table), command="SELECT")


def add_constraint(table: str, name: str, definition: str) -> str:
    return (
        f"DO $step$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{name}' "
        f"AND conrelid = '{table}'::regclass) THEN "
        f"ALTER TABLE {table} ADD CONSTRAINT {name} {definition} NOT VALID; "
        "END IF; END $step$"
    )


def _live_definition(signature: str) -> str:
    return (
        op.get_bind()
        .execute(
            text("SELECT pg_get_functiondef(CAST(:name AS regprocedure))"), {"name": signature}
        )
        .scalar_one()
    )


def _swap(definition: str, edits: tuple[tuple[str, str], ...], *, restore: bool, name: str) -> str:
    """Apply or take out each edit once; an edit already in the wanted state is left alone.

    The new text decides the state, because a new text may extend its old one.
    """

    for old, new in edits:
        if new in definition:
            if restore:
                definition = definition.replace(new, old, 1)
        elif old not in definition:
            raise RuntimeError(f"unexpected {name} definition")
        elif not restore:
            definition = definition.replace(old, new, 1)
    return definition


GUARD = "public.lodge_projection_edge_access_guard()"
# The guard reads the relationship row already; it copies the endpoint stamps from it.
_GUARD_EDITS = (
    (
        "    matched integer;\nBEGIN",
        "    matched integer;\n    rel_from_project uuid;\n    rel_to_project uuid;\nBEGIN",
    ),
    (
        "        SELECT access_tuple_id, project_id, tenant_id\n"
        "        INTO relationship_tuple, relationship_project, relationship_tenant\n"
        "        FROM public.entity_relationships WHERE id = NEW.relationship_id;",
        "        SELECT access_tuple_id, project_id, tenant_id,\n"
        "               from_entity_project_id, to_entity_project_id\n"
        "        INTO relationship_tuple, relationship_project, relationship_tenant,\n"
        "             rel_from_project, rel_to_project\n"
        "        FROM public.entity_relationships WHERE id = NEW.relationship_id;",
    ),
    (
        "    NEW.access_tuple_id := public.lodge_combine_access_tuples(\n"
        "        owning_project, ARRAY[NEW.own_access_tuple_id, projection_tuple, "
        "relationship_tuple]);",
        "    NEW.from_entity_project_id := rel_from_project;\n"
        "    NEW.to_entity_project_id := rel_to_project;\n"
        "    NEW.access_tuple_id := public.lodge_combine_access_tuples(\n"
        "        owning_project, ARRAY[NEW.own_access_tuple_id, projection_tuple, "
        "relationship_tuple]);",
    ),
)


def guard_definition(*, restore: bool) -> str:
    """The live projection-edge guard with the stamp copy added, or taken out again."""

    return _swap(_live_definition(GUARD), _GUARD_EDITS, restore=restore, name=GUARD)


PROPERTY_SEARCH = "public.lodge_property_value_candidate_ids(uuid,text,text,text,jsonb,text,uuid[])"


def property_search_definition(*, restore: bool) -> str:
    """Constrain the definer's candidate IDs to the caller's readable projects."""

    readable = READABLE_PROJECTS.replace("'", "''")
    guard = (
        f"    IF NOT ({PRIVILEGED_INVOKER}) AND NOT (p_project = ANY ({READABLE_PROJECTS})) "
        "THEN RETURN; END IF;\n"
    )
    anchor = (
        "    RETURN QUERY EXECUTE\n        'SELECT v.id FROM public.ontology_property_values v '"
    )
    endpoint = (
        " AND (v.relationship_id IS NULL OR EXISTS (SELECT 1 FROM public.entity_relationships r "
        "WHERE r.id = v.relationship_id "
        f"AND (r.from_entity_project_id IS NULL OR r.from_entity_project_id = ANY ({readable})) "
        f"AND (r.to_entity_project_id IS NULL OR r.to_entity_project_id = ANY ({readable})))) "
    )
    old_query = (
        "        'WHERE v.project_id = $1 AND v.property_name = $2 AND (' || predicate || ') '"
    )
    new_query = (
        f"{old_query}\n        || CASE WHEN {PRIVILEGED_INVOKER} THEN '' ELSE '{endpoint}' END"
    )
    old_visible = (
        "        WHERE project_id = p_project\n          AND (tenant_id IS NOT DISTINCT FROM tenant"
    )
    new_visible = (
        "        WHERE public.lodge_access_project_governs(tenant_id, project_id, p_project) "
        "AND (tenant_id IS NOT DISTINCT FROM tenant"
    )
    edits = ((anchor, guard + anchor), (old_query, new_query), (old_visible, new_visible))
    return _swap(_live_definition(PROPERTY_SEARCH), edits, restore=restore, name=PROPERTY_SEARCH)


GRAPH_COMPLETE = "public.lodge_graph_input_complete(uuid,uuid[],uuid[],text,text[],text[],uuid)"


def graph_complete_definition(*, restore: bool) -> str:
    """A definer completeness probe must not inspect an unreadable frontier."""

    anchor = "IF NOT public.lodge_has_access_principal()"
    guarded = (
        anchor + f" OR NOT (p_project = ANY ({READABLE_PROJECTS})) "
        "OR p_frontier IS NULL OR EXISTS (SELECT 1 FROM unnest(p_frontier) requested(id) "
        "WHERE requested.id IS NULL OR NOT EXISTS (SELECT 1 FROM public.entities frontier "
        "WHERE frontier.id=requested.id AND frontier.project_id=p_project "
        "AND public.lodge_access_tenant_visible(frontier.tenant_id) "
        f"AND ({main_owned_sql('frontier', table='entities')} "
        "OR frontier.project_branch_id = p_branch) "
        "AND (frontier.access_tuple_id IS NULL OR EXISTS ("
        "SELECT 1 FROM public.principal_visible_tuples visible "
        "WHERE visible.tuple_id=frontier.access_tuple_id "
        "AND visible.principal_kind=current_setting('lodge.principal_kind',true) "
        "AND visible.principal_id=current_setting('lodge.principal_id',true))) "
        "AND frontier.id <> ALL (ARRAY(SELECT public.lodge_access_held_ids('entity'))) "
        "AND frontier.project_id <> ALL (ARRAY(SELECT public.lodge_pending_access_projects()))))"
    )
    return _swap(
        _live_definition(GRAPH_COMPLETE), ((anchor, guarded),), restore=restore, name=GRAPH_COMPLETE
    )


def drop_invalid_indexes(names: tuple[str, ...] = tuple(INDEXES)) -> None:
    """A concurrent build that failed leaves an invalid index that IF NOT EXISTS would keep."""

    listed = ", ".join(f"'{name}'" for name in names)
    invalid = (
        op.get_bind()
        .execute(
            text(
                "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                f"WHERE c.relname IN ({listed}) AND NOT i.indisvalid"
            )
        )
        .scalars()
        .all()
    )
    with op.get_context().autocommit_block():
        for name in invalid:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")


def swap_covering_indexes(*, restore: bool) -> None:
    """Build each covering index concurrently, then drop the one it replaces.

    A run stopped between the steps resumes: a finished build is kept, a failed one is
    dropped and rebuilt, and the replaced index goes only once its successor is valid.
    """

    for replaced, (replacement, replaced_definition, definition) in COVERING_SWAPS.items():
        build, retire = (replaced, replacement) if restore else (replacement, replaced)
        body = replaced_definition if restore else definition
        drop_invalid_indexes((build,))
        with op.get_context().autocommit_block():
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {build} ON {CONTRIBUTIONS} {body}")
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {retire}")
