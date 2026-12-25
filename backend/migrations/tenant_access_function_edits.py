"""The edit table: which access function changes, and how (see ``tenant_access_patches``).

Four kinds of change, named for what the old text assumed:

* the visibility cache is per principal and tuple, so reads stop filtering it by
  the project that administers the tuple;
* a tuple, key or grant handed to a function must belong to the project's
  vocabulary scope (its tenant) instead of to the project itself;
* a fence that asks whether a project holds tuples also counts tuples it shares;
* a dimension is found by the name its project uses for it, and its stored key is
  qualified by the administering project.
"""

from __future__ import annotations

from backend.migrations.tenant_access_patches import (
    Edit,
    Rx,
    dimension_reach,
    key_reach,
    local_key,
    no_visibility_project,
    tuple_governed,
    tuple_scope,
)

EDITS: dict[str, tuple[Edit | Rx, ...]] = {}


def add(signature: str, *edits: Edit | Rx) -> None:
    if signature in EDITS:
        raise RuntimeError(f"{signature} is edited twice")
    EDITS[signature] = edits


# Readers of the caller's visible tuples.
for _signature, _count in {
    "lodge_private.admitted_tuple_evidence_set(uuid,text,uuid[],text,text[])": 1,
    "lodge_private.history_caller_can_read(uuid,uuid,uuid)": 1,
    "lodge_private.model_qualification_file(uuid,uuid,uuid,text,boolean)": 1,
    "lodge_private.model_qualification_model(uuid,uuid,boolean)": 1,
    "lodge_private.pipeline_document_units(uuid,uuid,jsonb)": 1,
    "lodge_private.pipeline_snapshot_admit(uuid,uuid,uuid,uuid,text,text)": 1,
    "public.lodge_admitted_document_payload_evidence(uuid,uuid,text)": 1,
    "public.lodge_denied_access_operations(uuid,text,uuid[],text)": 1,
    "public.lodge_hidden_properties(text,uuid[])": 1,
    "public.lodge_history_operation_denied(uuid,text,uuid,text)": 1,
}.items():
    add(_signature, *no_visibility_project(_count))

# Readers that also check the tuple they were handed belongs to the project.
add(
    "public.lodge_attest_table_branch_copy(text,text,text)",
    tuple_scope("t", "project", 2),
    *no_visibility_project(2),
)
add(
    "public.lodge_attest_table_source_rows(text,text,text)",
    tuple_scope("t", "project"),
    *no_visibility_project(1),
)
add(
    "public.lodge_inherit_derived_table(uuid,uuid,jsonb)",
    tuple_scope("t", "p_project"),
    *no_visibility_project(1),
)
add(
    "public.lodge_model_serving_intent(text,text,text)",
    tuple_scope("t", "project", 2),
    key_reach("key", "project", 2),
    *no_visibility_project(2),
)
add(
    "public.lodge_model_snapshot_command(text,text,text)",
    tuple_scope("t", "project", 2),
    key_reach("key", "project", 1),
    *no_visibility_project(3),
)
add(
    "public.lodge_pipeline_snapshot_context(uuid,uuid,uuid,text)",
    tuple_scope("t", "p_project"),
    *no_visibility_project(1),
)
add(
    "public.lodge_sign_table_destination_rows(text,text,text)",
    tuple_scope("t", "project"),
    *no_visibility_project(1),
)

# Functions that validate a tuple, key or contribution against the project.
add(
    "lodge_private.capture_sealed_requirement()",
    tuple_scope("t", "NEW.project_id"),
    key_reach("k", "NEW.project_id"),
)
add(
    "lodge_private.entity_lineage_scope_sources_changed()",
    Rx(
        r"JOIN public\.access_tuples t ON t\.id=c\.tuple_id AND t\.project_id=c\.project_id",
        "JOIN public.access_tuples t ON t.id=c.tuple_id",
    ),
)
add(
    "lodge_private.marking_authority_change_allowed(uuid,uuid,uuid,uuid,boolean,boolean,boolean)",
    tuple_scope("t", "p_project"),
)
add(
    "lodge_private.merge_marking_column_originals()",
    Rx(r"ON t\.id=NEW\.tuple_id AND t\.project_id=NEW\.project_id AND", "ON t.id=NEW.tuple_id AND"),
)
for _signature in (
    "lodge_private.network_binary_blocked_targets(uuid,text)",
    "public.lodge_network_binary_open_property_values(uuid,text)",
):
    add(
        _signature,
        Rx(
            r"requirement ON requirement\.project_id=contribution\.project_id\s+AND "
            r"requirement\.id=contribution\.tuple_id",
            "requirement ON requirement.id=contribution.tuple_id",
        ),
    )
add(
    "lodge_private.refresh_entity_lineage_scope(uuid,uuid[])",
    Rx(
        r"JOIN public\.access_tuples t ON t\.id=c\.tuple_id AND t\.project_id=c\.project_id",
        "JOIN public.access_tuples t ON t.id=c.tuple_id",
    ),
    Rx(
        r"JOIN public\.access_tuples t ON t\.id=c\.tuple_id AND t\.project_id=p_project",
        "JOIN public.access_tuples t ON t.id=c.tuple_id AND "
        "public.lodge_access_in_scope(t.tenant_id, t.project_id, p_project)",
    ),
)
add(
    "lodge_private.retain_copy_evidence(uuid,text,uuid,uuid,jsonb)",
    Rx(
        r"a\.project_id=p_project",
        "public.lodge_access_in_scope(a.tenant_id, a.project_id, p_project)",
    ),
)
add(
    "lodge_private.set_access_field_contribution(uuid,text,uuid,text,uuid,text,uuid)",
    Edit(
        "SELECT 1 FROM public.access_tuples WHERE id=p_tuple AND project_id=p_project",
        "SELECT 1 FROM public.access_tuples WHERE id=p_tuple AND "
        "public.lodge_access_in_scope(tenant_id, project_id, p_project)",
    ),
)
add(
    "public.lodge_table_row_provenance_valid(uuid,uuid,jsonb)",
    Edit(
        "WHERE t.project_id=p_project AND t.id=requirement.value::uuid",
        "WHERE public.lodge_access_in_scope(t.tenant_id, t.project_id, p_project) "
        "AND t.id=requirement.value::uuid",
    ),
)
add(
    "public.lodge_aggregate_source_requirements(uuid,uuid,text,uuid)", tuple_scope("t", "p_project")
)
add("lodge_private.table_column_key_evidence(uuid,uuid)", tuple_scope("t", "p_project"))
add(
    "public.lodge_library_item_access(uuid,text,uuid,text,text)",
    Rx(
        r"g\.project_id = p_project",
        "public.lodge_access_in_scope(g.tenant_id, g.project_id, p_project)",
        2,
    ),
)

# Fences asking whether a project holds tuples count the tuples it shares too.
add("lodge_private.stamp_bundle_access()", tuple_governed("t", "NEW.project_id"))
add("lodge_private.on_entity_insert_bundle_access()", tuple_governed("t", "batch.project_id"))
add("public.lodge_project_has_access_tuples(uuid)", tuple_governed("t", "p_project"))
add("public.lodge_project_unrestricted_access(uuid)", tuple_governed("t", "p_project"))
add("public.lodge_project_copy_complete(uuid)", tuple_governed("t", "p_project"))
add(
    "public.lodge_model_history_review_floor(uuid)",
    Rx(
        r"WHERE t\.project_id=r\.project_id\)",
        "WHERE public.lodge_access_project_governs(t.tenant_id, t.project_id, r.project_id))",
    ),
    Rx(
        r"WHERE t\.project_id=r\.project_id AND NOT EXISTS\(",
        "WHERE public.lodge_access_project_governs(t.tenant_id, t.project_id, r.project_id) "
        "AND NOT EXISTS(",
    ),
    Rx(r"WHERE v\.project_id=t\.project_id AND v\.tuple_id=t\.id", "WHERE v.tuple_id=t.id"),
)
add(
    "public.lodge_summary_inputs_open(uuid)",
    Edit(
        "SELECT id FROM public.access_tuples WHERE project_id = p_project)",
        "SELECT t.id FROM public.access_tuples t WHERE "
        "public.lodge_access_project_governs(t.tenant_id, t.project_id, p_project))",
    ),
)
add(
    "public.lodge_access_governed_projects()",
    Edit(
        "SELECT DISTINCT t.project_id FROM public.access_tuples t\n"
        "    JOIN public.projects p ON p.id = t.project_id",
        "SELECT DISTINCT governed.project_id FROM (\n"
        "        SELECT t.project_id FROM public.access_tuples t\n"
        "        UNION SELECT s.project_id FROM lodge_private.access_shared_tuple_projects s\n"
        "    ) governed\n"
        "    JOIN public.projects p ON p.id = governed.project_id",
    ),
)

# Guards over the records themselves: a parent or own tuple may come from any
# project of the same tenant.
add(
    "public.lodge_record_access_guard()",
    Edit(
        "            ELSIF parent_project IS DISTINCT FROM owning_project THEN\n"
        "                RAISE EXCEPTION 'access parent belongs to another project' "
        "USING ERRCODE = '23514';",
        "            ELSIF parent_project IS DISTINCT FROM owning_project\n"
        "               AND public.lodge_access_scope(parent_project)\n"
        "                   IS DISTINCT FROM public.lodge_access_scope(owning_project) THEN\n"
        "                RAISE EXCEPTION 'access parent belongs to another project' "
        "USING ERRCODE = '23514';",
    ),
    tuple_scope("t", "owning_project"),
)
add(
    "public.lodge_projection_edge_access_guard()",
    Edit(
        "        IF relationship_project IS DISTINCT FROM owning_project THEN",
        "        IF relationship_project IS DISTINCT FROM owning_project\n"
        "           AND public.lodge_access_scope(relationship_project)\n"
        "               IS DISTINCT FROM public.lodge_access_scope(owning_project) THEN",
    ),
    tuple_scope("t", "owning_project"),
)

# Keys and dimensions a project names.
add(
    "lodge_private.configure_marking(uuid,uuid,uuid,text,jsonb)",
    key_reach("k", "p_project", 3),
    local_key("d", 3),
    Edit(
        "        INSERT INTO public.access_dimensions(tenant_id,project_id,kind,key,name)\n"
        "        VALUES(tenant,p_project,'marking','operator_markings','Markings') "
        "ON CONFLICT(project_id,key) DO NOTHING;\n"
        "        SELECT id INTO dimension FROM public.access_dimensions WHERE project_id=p_project "
        "AND key='operator_markings' AND kind='marking';",
        "        dimension:=public.lodge_access_dimension_id(p_project,'operator_markings');\n"
        "        IF dimension IS NULL THEN\n"
        "            INSERT INTO public.access_dimensions(tenant_id,project_id,kind,key,name)\n"
        "            VALUES(tenant,p_project,'marking','operator_markings','Markings');\n"
        "            dimension:=public.lodge_access_dimension_id(p_project,'operator_markings');\n"
        "        END IF;\n"
        "        IF NOT EXISTS(SELECT 1 FROM public.access_dimensions WHERE id=dimension "
        "AND kind='marking') THEN dimension:=NULL; END IF;",
    ),
    Edit(
        "ON CONFLICT(dimension_id,key_id,holder_kind,holder_id) DO UPDATE",
        "ON CONFLICT(project_id,dimension_id,key_id,holder_kind,holder_id) DO UPDATE",
    ),
)
add("lodge_private.key_action_authorized(uuid,uuid,uuid,text)", key_reach("k", "p_project"))
add("lodge_private.marking_key_aliases(uuid,text[])", key_reach("canonical", "p_project"))
add(
    "lodge_private.marking_operator_key(uuid,uuid,uuid)",
    Edit(
        "JOIN public.projects p ON p.id=k.project_id\n"
        "    WHERE k.id=p_key AND p.id=p_project AND d.kind='marking' AND d.key<>'lodge_system'",
        "JOIN public.projects p ON p.id=p_project\n"
        "    WHERE k.id=p_key AND public.lodge_access_key_in_project(k.id,p_project) "
        "AND d.kind='marking' AND public.lodge_access_local_key(d.key)<>'lodge_system'",
    ),
)
add(
    "lodge_private.robot_marking_source_current(uuid,boolean)",
    key_reach("k", "a.project_id"),
    key_reach("parent_key", "p.project_id"),
)
add("lodge_private.marking_generation_walk(uuid)", key_reach("key", "previous.project_id"))
add(
    "public.lodge_operate_marking(text,text)",
    Edit(
        "JOIN public.access_keys k ON k.project_id=p.id\n        JOIN public.access_dimensions d",
        "JOIN public.access_keys k ON public.lodge_access_key_in_project(k.id,p.id)\n"
        "        JOIN public.access_dimensions d",
    ),
    local_key("d", 3),
)
add(
    "lodge_private.former_members_folder(uuid)",
    Edit(
        "    WHERE d.project_id = p_project AND d.key = 'library_former_members';",
        "    WHERE d.id = public.lodge_access_dimension_id(p_project, 'library_former_members');",
    ),
)
add(
    "lodge_private.sharing_edit_dimension(uuid,uuid)",
    Edit(
        "WHERE d.project_id=p_project AND d.key='sharing_edit_'||replace(p_source::text,'-','')",
        "WHERE d.id=public.lodge_access_dimension_id("
        "p_project,'sharing_edit_'||replace(p_source::text,'-',''))",
    ),
)
add(
    "lodge_private.sharing_source(uuid,text,uuid)",
    Edit(
        "WHERE d.project_id=p_project AND d.key='sharing_'||replace(source_id::text,'-','')",
        "WHERE d.id=public.lodge_access_dimension_id("
        "p_project,'sharing_'||replace(source_id::text,'-',''))",
    ),
)
add(
    "lodge_private.sharing_rule_guard()",
    Edit(
        "WHERE id = (scope->>'dimension_id')::uuid AND project_id = NEW.project_id;",
        "WHERE id = (scope->>'dimension_id')::uuid\n"
        "          AND public.lodge_access_dimension_in_project(id, NEW.project_id);",
    ),
    Edit(
        "IF dimension.key LIKE 'sharing\\_edit\\_%' THEN",
        "IF public.lodge_access_local_key(dimension.key) LIKE 'sharing\\_edit\\_%' THEN",
    ),
    Edit(
        "source := substr(dimension.key, 14);",
        "source := substr(public.lodge_access_local_key(dimension.key), 14);",
    ),
    Edit(
        "ELSIF dimension.key LIKE 'sharing\\_%' THEN",
        "ELSIF public.lodge_access_local_key(dimension.key) LIKE 'sharing\\_%' THEN",
    ),
    Edit(
        "source := substr(dimension.key, 9);",
        "source := substr(public.lodge_access_local_key(dimension.key), 9);",
    ),
    Edit(
        "CASE WHEN dimension.key LIKE 'sharing\\_edit\\_%' THEN 'edit' ELSE '' END",
        "CASE WHEN public.lodge_access_local_key(dimension.key) LIKE 'sharing\\_edit\\_%' "
        "THEN 'edit' ELSE '' END",
    ),
)
add(
    "lodge_private.system_folder_restrictions(uuid,jsonb,uuid[])",
    dimension_reach("d", "p_project", 2),
)
add(
    "lodge_private.validate_access_configuration_scope()",
    Edit(
        "IF NOT EXISTS (SELECT 1 FROM public.access_dimensions WHERE id = NEW.dimension_id "
        "AND project_id = NEW.project_id)",
        "IF NOT public.lodge_access_dimension_in_project(NEW.dimension_id, NEW.project_id)",
    ),
    Edit(
        "OR (NEW.key_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.access_keys\n"
        "               WHERE id = NEW.key_id AND dimension_id = NEW.dimension_id "
        "AND project_id = NEW.project_id)) THEN",
        "OR (NEW.key_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM public.access_keys\n"
        "               WHERE id = NEW.key_id AND dimension_id = NEW.dimension_id)) THEN",
    ),
)
add(
    "public.lodge_access_input_purposes(uuid,text)",
    Edit(
        "AND d.project_id=p_project\n",
        "AND public.lodge_access_dimension_in_project(d.id,p_project)\n",
    ),
)
add(
    "public.lodge_publish_access_input_policy(text,text)",
    Edit(
        "AND d.project_id=saved.project_id\n",
        "AND public.lodge_access_dimension_in_project(d.id,saved.project_id)\n",
    ),
    Edit(
        "AND k.dimension_id=d.id AND k.project_id=saved.project_id",
        "AND k.dimension_id=d.id",
    ),
)
add(
    "public.lodge_library_access_names(uuid,uuid[])",
    key_reach("k", "p_project"),
    dimension_reach("d", "p_project"),
)
add(
    "public.lodge_library_access_vocabulary(uuid)",
    dimension_reach("d", "p_project"),
    Edit(
        "'id', d.id, 'kind', d.kind, 'key', d.key,",
        "'id', d.id, 'kind', d.kind, 'key', public.lodge_access_local_key(d.key),",
    ),
)
add(
    "public.lodge_library_set_folder_access(uuid,uuid,jsonb,uuid[],boolean)",
    dimension_reach("d", "p_project", 2),
)
add(
    "public.lodge_viewer_access_keys(uuid)",
    Edit(
        "SELECT d.key, d.name, d.kind,",
        "SELECT public.lodge_access_local_key(d.key), d.name, d.kind,",
    ),
    Edit(
        "WHERE g.project_id = p_project\n",
        "WHERE public.lodge_access_dimension_in_project(d.id, p_project)\n",
    ),
    Edit("ORDER BY d.key, k.value;", "ORDER BY public.lodge_access_local_key(d.key), k.value;"),
)
add(
    "public.lodge_principal_cleared_markings(uuid)",
    Edit(
        "(p_project IS NULL OR g.project_id = p_project)",
        "(p_project IS NULL OR public.lodge_access_dimension_in_project(d.id, p_project))",
    ),
)
