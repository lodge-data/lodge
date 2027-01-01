from __future__ import annotations

from backend.core.agent.ontology_workspace.type_property_schema import TYPE_PROPERTY_SCHEMA

from .runtime_control_fields import RUNTIME_CONTROL_FIELDS

WORKSPACE_ACTIONS = {"update_settings"}
DEFINITION_ACTIONS = {
    "merge_property_values",
    "create_entity_type",
    "update_entity_type",
    "deprecate_entity_type",
    "undeprecate_entity_type",
    "create_relationship_type",
    "update_relationship_type",
    "deprecate_relationship_type",
    "undeprecate_relationship_type",
}
RUN_ACTIONS = {
    "start_extraction_batch",
    "pause_extraction_batch",
    "resume_extraction_batch",
    "cancel_extraction_batch",
    "start_resolution_run",
    "cancel_resolution_run",
}
# DataTable -> live ontology (the tabular ingest): profile a table,
# author + activate a mapping contract, materialize rows into live
# entities/relationships. This is how world state is built from
# tabular sources; sandbox proposal targets are never a substitute.
TABULAR_ACTIONS = {
    "profile_table",
    "create_table_mapping",
    "materialize_table_mapping",
    "cancel_table_materialization",
    "retire_table_mapping",
    "pause_table_mapping",
    "resume_table_mapping",
    "preview_table_mapping_purge",
    "purge_table_mapping",
    "cancel_table_mapping_purge",
    "list_table_mappings",
}
# Direct lifecycle-state initialization for materialized operational
# entities (bulk). Normal transitions still flow through governed
# operations; this exists so a freshly materialized world can enter its
# state machines at the correct current state.
STATE_ACTIONS = {"set_object_states"}
# Resumable placement for a geo-bound type too large to place inside the type
# write. One call does a bounded slice and returns a cursor; the caller repeats
# until done. Separate from DEFINITION_ACTIONS because it changes no
# definition -- it applies one that already exists.
GEO_ACTIONS = {"place_entity_type_geometry"}
# Geofences: a drawn ring promoted into a named zone object so rules can fire
# on it. Authoring, retiring, and the listing that a zone rule's geofence_id
# comes from.
GEOFENCE_ACTIONS = {"create_geofence", "list_geofences", "archive_geofence"}
#: The geofence actions that change the graph. ``list_geofences`` must stay out
#: of this set: it is the read a zone rule's author does to find its fence, and
#: classing it as a mutation would make the loop demand provenance for a
#: listing. Same rule, same reason, as ``RULE_MUTATION_ACTIONS`` below.
GEOFENCE_MUTATION_ACTIONS = {"create_geofence", "archive_geofence"}
# Resolution contract authoring: list what exists (plus the option
# space), and configure per-type contracts. Select within existing delegated
# policy and budgets; missing semantic or spending decisions stay with the operator.
RESOLUTION_CONTRACT_ACTIONS = {
    "list_resolution_contracts",
    "configure_resolution",
}
PLATFORM_MODEL_ACTIONS = {"list_platform_models", "bind_platform_model"}
# Entity-embedding reconciles: the preparation step a probabilistic run
# depends on. The ANN candidate lane blocks on entity_embeddings, so entities
# ingested or merged since the last refresh are invisible to it and the run
# quietly considers a fraction of the graph. Queueing and cancelling are
# worker-backed; listing is the poll that follows.
EMBEDDING_RECONCILE_ACTIONS = {
    "reconcile_entity_embeddings",
    "list_embedding_reconcile_runs",
    "cancel_embedding_reconcile",
}
#: The reconcile actions that spend compute or stop work in flight.
#: ``list_embedding_reconcile_runs`` must stay out of this set: it is the
#: status poll, and classing it as a mutation would make the loop prompt an
#: operator for every progress check.
EMBEDDING_RECONCILE_MUTATION_ACTIONS = {
    "reconcile_entity_embeddings",
    "cancel_embedding_reconcile",
}
# Action types: what an operator or a rule can DO to an object, and the graph
# writes that follow. These arrived with the retired Operations workspace.
OPERATION_TYPE_ACTIONS = {
    "create_operation_type",
    "update_operation_type",
}
RULE_ACTIONS = {
    "create_rule",
    "set_rule_enabled",
    "list_rules",
    "simulate_rule",
}
#: The rule actions that change what the project does on its own. ``list_rules``
#: and ``simulate_rule`` are pure reads and must stay out of this set, or the
#: loop will demand provenance for a listing and prompt for a simulation.
RULE_MUTATION_ACTIONS = {"create_rule", "set_rule_enabled"}

# Every action here has branch-scoped definitions, mapping contracts, runs,
# and outputs. Keep this beside the authoritative action sets so the project
# branch manifest cannot drift into a second hand-maintained enum.
BRANCH_SAFE_ACTIONS = (
    DEFINITION_ACTIONS
    | RUN_ACTIONS
    | TABULAR_ACTIONS
    | RESOLUTION_CONTRACT_ACTIONS
    | PLATFORM_MODEL_ACTIONS
    | EMBEDDING_RECONCILE_ACTIONS
    | GEO_ACTIONS
    | GEOFENCE_MUTATION_ACTIONS
    | OPERATION_TYPE_ACTIONS
    | RULE_MUTATION_ACTIONS
)

CONTROL_ONTOLOGY_WORKSPACE_SCHEMA = {
    "description": (
        "Build and operate the project ontology from the Data Map. "
        "MODELING INVARIANT: never create an entity type whose identity is "
        "only a time period (season, year, month, edition, tenure) or use a "
        "period entity as a container for repeated rows. Use date/season "
        "columns, aggregation='time_series' with time_series_properties, and "
        "valid_from_column/valid_to_column on interval relationships instead. "
        "A standalone period entity requires an explicit operator request and "
        "independent rich facts; do not infer one from repeated year/season "
        "rows. Then define/update/deprecate entity and "
        "relationship types through the ontology validators, and control "
        "extraction batches and entity-resolution runs, and merge observed "
        "property value spellings into a canonical value "
        "(merge_property_values). To load files or tables as records, use the "
        "load_records tool instead: one call covers types, links, mappings and "
        "loads. The separate steps are here for changing one of them: "
        "profile_table (column stats + candidate "
        "keys/relationships), create_table_mapping (author a mapping "
        "contract: entity_type, identity_columns, aggregation "
        "[row_per_entity|latest_per_identity|time_series], name_column or "
        "name_template, property_mappings, relationship_mappings as joins; "
        "types must already exist), then materialize_table_mapping to queue "
        "deterministic worker projection into LIVE entities/relationships; it returns "
        "immediately with status=queued, so wait for the run id with "
        "await_background_work before verifying counts. A repeated materialize call "
        "returns and redispatches the same active run; never create or request "
        "a replacement mapping because a run appears stale. The returned stage, "
        "row counters, lease expiry, and stalled flag are authoritative. Use "
        "cancel_table_materialization with run_id to stop queued/running work. "
        "pause_table_mapping with mapping_id stops a mapping's automatic re-runs "
        "(scheduled refreshes, source syncs, pipeline steps, automatic repairs) and "
        "cancels the automatic runs it has queued, without retiring it; a manual "
        "materialize_table_mapping still runs. Use it when a mapping keeps failing and "
        "holding the queue; resume_table_mapping turns automatic re-runs back on. "
        "Model-backed inferred "
        "relationships are separate opt-in compute via "
        "include_inferred_relationships=true. Run "
        "query_ontology_workspace action='validate' after definition edits. "
        "Entities reach the map only through their type's geo_binding, which "
        "names the properties already holding coordinates; adding a property "
        "called 'location' places nothing. "
        "Author ACTION TYPES here too (create_operation_type / "
        "update_operation_type): an action is what an operator or a rule can "
        "DO to an object of a given type, and its effect_schema declares every "
        "graph write it performs. REUSE-FIRST INVARIANT: before calling "
        "create_relationship_type or create_operation_type, inspect existing "
        "relationship types (including cross-project types) and operation types "
        "on the project; reuse or extend an existing type/action instead of "
        "creating a parallel one with the same endpoints or write footprint "
        "(pass allow_overlap=true only when a genuinely distinct model is "
        "required). Remove any scratch/test records you create on a branch "
        "before finishing. Operation type updates preserve omitted "
        "fields and reject target_entity_type changes; create a new action "
        "type when the target object type changes. For researched collections "
        "that must become durable ontology facts, give the action an "
        "upsert_related_entities graph effect instead of leaving the records "
        "in agent prose or transient rows. "
        "Author RULES here as well (create_rule, set_rule_enabled, list_rules, "
        "simulate_rule). A rule is flat -- trigger, condition, effect -- and "
        "fires for ONE object at a time, so one object waiting on approval "
        "never blocks another. Express a multi-step lifecycle as chained rules "
        "linked by state, not as one rule with several effects. New rules are "
        "created disabled; simulate them against a real object first, then "
        "set_rule_enabled. "
        "An operational object type is an ordinary create_entity_type with "
        "stratum='operational' and an operational_config; there is no separate "
        "action for one. "
        "GEOFENCES (create_geofence, list_geofences, archive_geofence) turn a "
        "drawn ring into a named zone object, which is what lets a rule fire on "
        "it: zone_entered, zone_exited and zone_dwell take the geofence_id from "
        "list_geofences. A zone rule targets the OCCUPANT's entity type, not "
        "the fence. "
        "ENTITY RESOLUTION is configured with configure_resolution and then "
        "uses approved ready model pins. list_platform_models discovers certified "
        "publications and permitted serving profiles under existing project policy; "
        "bind_platform_model creates a consumer-owned pin in the current branch. "
        "It provisions no compute or policy. M2 retrieves candidates; M3 adjudicates "
        "bounded pairs. After binding, inspect list_resolution_contracts before "
        "selecting models and a per-source resolution policy. Resolution is "
        "prepared for the selected contract before it is started. If its "
        "blocking rules use embedding_ann, candidates read vectors that must "
        "be current after ingest, materialization or merges: call "
        "reconcile_entity_embeddings before start_resolution_run, wait for its run "
        "id with await_background_work, and check that it succeeded. It is a "
        "queued worker job with live progress; cancel_embedding_reconcile "
        "stops one. SQL/trigram candidate paths do not require embedding refresh. "
        "This tool never executes ontology operation runs and never resets "
        "project resolution state."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": sorted(
                    WORKSPACE_ACTIONS
                    | DEFINITION_ACTIONS
                    | RUN_ACTIONS
                    | TABULAR_ACTIONS
                    | STATE_ACTIONS
                    | RESOLUTION_CONTRACT_ACTIONS
                    | PLATFORM_MODEL_ACTIONS
                    | EMBEDDING_RECONCILE_ACTIONS
                    | GEO_ACTIONS
                    | GEOFENCE_ACTIONS
                    | OPERATION_TYPE_ACTIONS
                    | RULE_ACTIONS
                ),
            },
            "workspace_id": {"type": "string"},
            "type_id": {"type": "string"},
            "relationship_type_id": {"type": "string"},
            "name": {
                "type": "string",
                "description": (
                    "For bind_platform_model, the optional model display name. "
                    "For ontology definition actions, the snake_case identifier. "
                    "On a create action this names "
                    "the new definition. On an update action it ADDRESSES an "
                    "existing one and is never written: the update refuses a "
                    "rename rather than silently keeping the old name. "
                    "Changing an identifier is a migration that rewrites "
                    "existing records too, which an operator runs from "
                    "Data Map > Backups & import > Migrate; there is no agent "
                    "action for it. Never substitute deprecate-and-recreate: "
                    "a deprecated name stays reserved and cannot be reused. "
                    "If what you want is the label a reader sees, that is "
                    "display_name and it is freely editable."
                ),
            },
            "display_name": {
                "type": "string",
                "description": (
                    "The human label, freely changeable on update. This, not "
                    "name, is what a reader sees."
                ),
            },
            "description": {"type": "string"},
            "acknowledge_dependents": {
                "type": "boolean",
                "description": (
                    "deprecate_entity_type only: proceed although relationship types or "
                    "mappings of other projects use this type. Without it the action is "
                    "refused with the list of those dependents; read it before repeating."
                ),
            },
            "settings_json": {"type": "object"},
            **TYPE_PROPERTY_SCHEMA,
            "defer_geo_placement": {
                "type": "boolean",
                "description": (
                    "Save the geo_binding without placing the type's entities "
                    "in this call. Required only when the type has more "
                    "entities than can be placed inside one request, which the "
                    "ordinary write refuses outright. Setting this is a promise "
                    "to then call place_entity_type_geometry until it returns "
                    "done=true; the returned processed count is not a count of "
                    "successfully resolved coordinates. Until you do, the type "
                    "is bound with entities not yet on the map."
                ),
            },
            "cursor": {
                "type": "string",
                "description": (
                    "place_entity_type_geometry only: the next_cursor returned "
                    "by the previous call. Omit for the first call."
                ),
            },
            "stratum": {
                "type": "string",
                "enum": ["world", "operational"],
                "description": (
                    "Which half of the ontology this type lives in. "
                    "'operational' types carry a lifecycle and are the only "
                    "types an operation action can target; 'world' types are "
                    "resolved reference data. Settable on create AND on "
                    "update, so a type declared in the wrong stratum is "
                    "promoted in place -- do not work around it by "
                    "deprecating the type and burning its name. Demoting a "
                    "type back to 'world' is allowed but leaves any action "
                    "already targeting it un-runnable and hidden from the "
                    "Operate view, so archive those actions first."
                ),
            },
            "parent_type": {
                "type": "string",
                "description": (
                    "Name of the supertype, which must share this type's "
                    "stratum. Send null to detach and make this a root type."
                ),
            },
            "icon": {
                "type": "string",
                "description": 'Send null or "" on update to remove it.',
            },
            "color": {
                "type": "string",
                "description": ("Hex like '#112233'. Send null or \"\" on update to remove it."),
            },
            "avatar_property": {
                "type": "string",
                "description": (
                    "Entity types: the url or string property that holds each record's "
                    "picture (a photo, a logo). Lodge fetches it once and serves it as "
                    "the record's avatar_url, on the map and graph, and through "
                    'getEntityAvatar in apps. Send null or "" on update to remove it.'
                ),
            },
            "summary_card": {
                "type": "object",
                "description": (
                    "Entity types: what a record's summary card shows. title_property, "
                    "fields (ordered property names), image (true, or {'property': name}), "
                    "stats, links. {} is the standard card."
                ),
            },
            "from_entity_type": {"type": "string"},
            "to_entity_type": {"type": "string"},
            "cardinality": {"type": "string"},
            "predicate_aliases": {"type": "array"},
            "inference_enabled": {"type": "boolean"},
            "inference_policy": {"type": "object"},
            "scope_kind": {"type": "string"},
            "document_ids": {"type": "array", "items": {"type": "string"}},
            "config": {"type": "object"},
            "batch_id": {"type": "string"},
            "run_id": {"type": "string"},
            "contract_id": {"type": "string"},
            "entity_type_name": {"type": "string"},
            "apply_auto_merge": {"type": "boolean"},
            "run_to_convergence": {"type": "boolean"},
            "datatable_id": {"type": "string"},
            "mapping_id": {"type": "string"},
            "mapping_config": {
                "type": "object",
                "description": (
                    "Mapping contract for create_table_mapping. Keys: "
                    "entity_type, identity_columns (list), aggregation, "
                    "identity_resolution (the source's saved identity policy: "
                    "identifier_claims with namespace, column and role "
                    "entity_unique|weak_signal|composite_component; composite_keys "
                    "with columns and scope: source_asset (the default) matches only "
                    "within this table, project matches the same entity across every "
                    "table of the type; strategy and "
                    "activation_gates). Inspect/reuse existing mappings and "
                    "list_resolution_contracts before choosing this source's policy. "
                    "Declare a project-scoped key only when it truly identifies the "
                    "same entity across sources; names or shared affiliations are "
                    "not hard IDs. Normalize fields in transforms, but perform "
                    "identity matching and merges through saved resolution contracts, "
                    "never an ad hoc fuzzy/dedup transform. Other keys: "
                    "name_column or name_template, property_mappings (a "
                    "row_per_entity mapping is refused when rows with the same "
                    "identity hold different values for a mapped column: map it "
                    "as a time series, use latest_per_identity, or set temporal: "
                    "false on that property mapping when one value is right), "
                    "relationship_mappings (joins; target_mapping_id may name "
                    "any version of the target mapping and follows it to the "
                    "current one, so dependents never need re-pointing after "
                    "the target is replaced; when no one mapping's rows name "
                    "the targets, an entry may instead set "
                    "target_identifier_namespace (a registered namespace "
                    "declared entity_unique for target_entity_type) with one "
                    "source column, linking each row to the one live record "
                    "holding that identifier claim, never creating one; when "
                    "that column holds record ids rather than the identifier, "
                    "also set source_record_entity_type (and "
                    "source_record_project_id for another project's records) "
                    "to match by the value each record claims in that "
                    "namespace; set row_requires_target true on identifier "
                    "entries when a row should become a record only if one "
                    "of them links it to a known record; each "
                    "entry may set "
                    "valid_from_column / valid_to_column to stamp the edge's "
                    "valid-time window from source columns holding ISO dates "
                    "or bare years, or valid_from_date / valid_to_date to stamp "
                    "one fixed date on every edge the entry materializes when "
                    "the table has no date column, e.g. a roster valid from "
                    '"2025-08-01"; each bound takes a column or a date, not '
                    "both), optional "
                    "latest_recency_column / time_series_properties (each may set "
                    "shadow: latest | first | mean | sum | min | max | count, the "
                    "reduction that summarizes the series into the scalar shown "
                    "on the entity; per-game stats want mean), optional "
                    "row_filter ({column: value}; only matching rows feed this "
                    "mapping, so a table with two rows per identity and date, "
                    "such as an offense and a defense line, becomes two "
                    "mappings onto the same entity with distinct property "
                    "names), optional replaces_mapping_id (the mapping on a "
                    "previous output table, e.g. the last model version's run, "
                    "whose entities this mapping updates in place by identity; "
                    "same entity_type, identity_columns and row_filter required; "
                    "use it instead of a fresh mapping plus archiving the old "
                    "entities). Prefer "
                    "aggregation='time_series' whenever a mapped column's "
                    "value depends on WHEN it was observed - latest_per_identity "
                    "keeps only the newest row and drops the rest of the "
                    "history; do not create a period entity to hold that "
                    "history. The "
                    "validator names any key it rejects."
                ),
            },
            "include_inferred_relationships": {
                "type": "boolean",
                "description": (
                    "Also run project-wide model-backed relationship inference. "
                    "Defaults to false so table projection remains deterministic and fast."
                ),
            },
            "force_rebuild": {
                "type": "boolean",
                "description": (
                    "Rebuild graph state even when the latest clean run already "
                    "matches the mapping and source. Use only for explicit repair."
                ),
            },
            "relationship_refresh": {
                "type": "boolean",
                "description": (
                    "For materialize_table_mapping: keep the latest completed run's "
                    "entities and re-resolve only this mapping's relationships. Use when "
                    "a relationship's targets changed (their mapping rematerialized or "
                    "was repaired) but this mapping's source and configuration did not; "
                    "it adds the links that now resolve and removes the ones that no "
                    "longer do in minutes, where force_rebuild rewrites everything for "
                    "hours. Refused when the source or mapping changed (materialize "
                    "normally), and for join-table, self-referential or "
                    "placeholder-creating relationships."
                ),
            },
            "confirm_retire": {
                "type": "array",
                "items": {"type": "string"},
                "description": ("Exact mapping names retire_table_mapping may retire."),
            },
            "confirm_purge": {
                "type": "string",
                "description": (
                    "For purge_table_mapping only: exact mapping name typed by "
                    "the operator after preview_table_mapping_purge completes. "
                    "Also pass that completed preview's run_id."
                ),
            },
            "purge_scope": {
                "type": "string",
                "enum": ["all", "links"],
                "description": (
                    "For preview_table_mapping_purge and purge_table_mapping: "
                    "'all' (default) removes every output only this mapping "
                    "supports. 'links' removes only the relationships only this "
                    "mapping supports, and keeps its records, their sources, "
                    "resolution decisions and merge history. purge_table_mapping "
                    "must use the same scope as the preview it names."
                ),
            },
            "allow_override": {"type": "boolean"},
            "allow_overlap": {
                "type": "boolean",
                "description": (
                    "For create_relationship_type and create_operation_type: "
                    "confirm creation after reviewing existing overlapping types "
                    "returned by the guard."
                ),
            },
            # Every configure_resolution field below is optional in the same
            # sense: omitting it keeps whatever the contract already has, and
            # only a contract that does not exist yet falls back to a default.
            # Send a field only to change it.
            **RUNTIME_CONTROL_FIELDS,
        },
        "required": ["action"],
    },
}
