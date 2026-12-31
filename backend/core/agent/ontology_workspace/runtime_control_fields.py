"""Resolution, lifecycle and operation inputs for the Studio control tool."""

from backend.models.knowledge.identity_resolution import RESOLUTION_STRATEGIES
from backend.models.knowledge.ontology_operations import OPERATION_ADAPTERS
from backend.models.knowledge.operational_rules import RULE_SEVERITIES, RULE_TRIGGER_KINDS
from backend.modules.ontology.geo.geofences import GEOFENCE_ZONE_KINDS
from backend.modules.ontology.identity_resolution.profiles import RESOLUTION_PROFILES
from backend.modules.ontology.operations.effect_shapes import VALUE_BINDING_GUIDANCE

RUNTIME_CONTROL_FIELDS = {
    "publication_id": {
        "type": "string",
        "description": "bind_platform_model only: exact available ID from list_platform_models.",
    },
    "serving_profile_id": {
        "type": "string",
        "description": (
            "bind_platform_model only: a permitted_serving_profile_ids entry "
            "from that publication. "
            "Uses the existing policy, certified resource shape and spending caps."
        ),
    },
    "make_default_encoder": {
        "type": "boolean",
        "description": (
            "bind_platform_model only: explicitly make M2 the current branch's default encoder. "
            "Defaults to false; refuses to replace an existing default. M3 cannot be an encoder."
        ),
    },
    "strategy": {
        "type": "string",
        "enum": sorted(RESOLUTION_STRATEGIES),
        "description": (
            "configure_resolution only: how the type resolves. Omit to "
            "keep the current strategy; a brand-new contract defaults "
            "to probabilistic_auto."
        ),
    },
    "resolution_profile": {
        "type": "string",
        "enum": sorted(RESOLUTION_PROFILES),
        "description": (
            "configure_resolution only: descriptive execution profile; this "
            "does not enable Fellegi-Sunter or select an adjudicator. Prefer "
            "resolution_model_id when the user chooses a Lodge Model Asset; "
            "list_resolution_contracts returns the same labeled choices shown "
            "in the workbench."
        ),
    },
    "resolution_model_id": {
        "type": "string",
        "description": (
            "configure_resolution only: governed Model Asset ID returned by "
            "list_resolution_contracts.options.configured_models. This pins "
            "the approved version, active release, ready deployment, approved "
            "model card, served identity, and render contract. Never invent an ID."
        ),
    },
    "hard_identifier_namespaces": {
        "type": "array",
        "items": {"type": "string"},
        "description": (
            "configure_resolution only: identifier namespaces that "
            "decide identity on their own. Omit to keep the configured "
            "namespaces; send [] to clear them."
        ),
    },
    "weak_identifier_namespaces": {
        "type": "array",
        "items": {"type": "string"},
        "description": (
            "configure_resolution only: identifier namespaces that "
            "support but do not decide identity. Omit to keep the "
            "configured namespaces; send [] to clear them."
        ),
    },
    "auto_apply_confidence": {
        "type": "number",
        "description": (
            "configure_resolution only: the learned-scorer confidence "
            "at or above which a decisive outcome auto-applies. Omit to "
            "keep the configured gate."
        ),
    },
    "review_mode": {
        "type": "string",
        "enum": ["manual", "llm"],
        "description": (
            "configure_resolution only: where the uncertain tail goes. "
            "'llm' uses the configured Codex judge under current policy and budget; "
            "'manual' retains the review path after M3 scoring. Without M3, the "
            "existing unpinned runtime may use Codex as its primary scorer even "
            "in manual mode, so confirm availability and cost before running. "
            "An unavailable pinned Model Asset holds instead of switching scorers. "
            "Omit to keep the configured mode."
        ),
    },
    "splink_blocking_config": {
        "type": "object",
        "description": (
            "configure_resolution only: how candidate pairs are found "
            "before anything scores them. LEAVE THIS FIELD UNSET unless "
            "the user asked for a specific change, or you have "
            "diagnosed a specific problem in a run you actually read. "
            "The deployment defaults are tuned and are correct for "
            "almost every project. Omitting the field keeps whatever "
            "the contract already has, including values an operator set "
            "in the UI or on the admin API, and still lets the service "
            "supply a supported semantic candidate lane when required. Inspect "
            "the saved contract: embedding_ann needs current embeddings, while "
            "SQL/trigram paths do not require an embedding refresh. "
            "Any key you do send replaces that key alone; "
            "every key you omit is carried forward, so never resend a "
            "value you did not mean to change. Two knobs are not "
            "harmless. max_block_size (default 200) is "
            "coverage-affecting: any duplicate-name group with more "
            "members than this is SKIPPED entirely, generates no "
            "candidate pairs, and is counted as oversized_blocks, so on "
            "a corpus whose duplicates concentrate in a few large name "
            "groups it drops exactly the pairs you most want; the "
            "answer to a large group is a name rule, not a lower ceiling. "
            "max_candidate_pairs (default 100000) bounds one scoring "
            "batch, and the blocking shard count is DERIVED from it "
            "(estimated pairs divided by this value, capped at 256), so "
            "lowering it multiplies the number of blocking passes the "
            "run makes rather than making the run cheaper, and past the "
            "cap it only shrinks scoring batches. It is not a cost dial "
            "and it is not a coverage dial; leave it alone. Other keys: "
            "blocking_rules (any of 'canonical_name_normalized', "
            "'weak_identifier', 'embedding_ann'), "
            "embedding_max_distance (cosine ceiling in [0.0, 1.0]; true "
            "duplicates sit at <=~0.24 and genuinely different entities "
            "at >=~0.53, so above ~0.6 the lane stops discriminating "
            "and floods candidates). The two neighbour knobs are not "
            "interchangeable and confusing them is the usual way a run "
            "ends up costing days: embedding_frontier_k (default 3) is "
            "how many neighbours per entity the scorer actually "
            "adjudicates, so pairs per pass is roughly entities times "
            "this and it is THE cost dial; embedding_top_k (default "
            "10, range 1-2000) is only the reservoir the frontier is "
            "drawn from, a cheap database LIMIT that never reaches the "
            "scorer, and a large one is how a dense duplicate packet "
            "gets captured in one pass instead of forcing another, so "
            "raise it freely and never lower it to make a run cheaper. "
            "embedding_ann also requires a non-empty "
            "embedding_model_version. Whatever you send is validated by "
            "the same validator the admin API uses; it names the "
            "offending key."
        ),
    },
    "cannot_link_rules": {
        "type": "array",
        "description": (
            "configure_resolution only: property conflicts that forbid "
            "a merge no matter how confident the scorer is (for "
            "example two people whose date_of_birth differs). Each "
            "entry is validated server-side and the message names the "
            "rule it rejected."
        ),
    },
    "survivorship_policy": {
        "type": "object",
        "description": (
            "configure_resolution only: which surviving value wins for "
            "each property when entities merge."
        ),
    },
    "metadata_json": {
        "type": "object",
        "description": (
            "configure_resolution only. The field that matters here is "
            "application_policy: set it to "
            "'auto_apply_all_schema_valid_m3_decisions' to apply every "
            "schema-valid learned-scorer outcome instead of routing the "
            "uncertain band to a review queue. That is a deliberate "
            "operator decision about repairing after the fact rather "
            "than reviewing before it; ask before setting it."
        ),
    },
    "limit": {
        "type": "integer",
        "description": (
            "list_embedding_reconcile_runs only: how many recent "
            "reconciles to return (1-50, default 10)."
        ),
    },
    "state_assignments": {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string"},
                "state": {"type": "string"},
            },
            "required": ["entity_id", "state"],
        },
        "description": (
            "For set_object_states: up to 500 {entity_id, state} rows. "
            "Usually unnecessary -- pass entity_type instead and the "
            "server selects every stateless object of that type. "
            "Each state must be declared on the entity's operational "
            "type; the whole batch applies atomically or not at all. "
            "States previously set by a governed operation run refuse "
            "to change without allow_override: true - ask the "
            "operator before sending it."
        ),
    },
    # --- Action types and rules, from the retired Operations tool ---
    "operation_type_id": {"type": "string"},
    "rule_id": {"type": "string"},
    "entity_id": {"type": "string"},
    "entity_type": {"type": "string"},
    "target_entity_type": {
        "type": "string",
        "description": (
            "The type the action runs on: an operational type (moves through its "
            "states) or a world type such as a part, vendor or person. A world "
            "type has no states, so its action takes no allowed_source_states or "
            "resulting_state and never moves the target's own state; it can still "
            "update the record, link it, and move a linked operational record's "
            "state."
        ),
    },
    "parameter_schema": {
        "type": "object",
        "description": (
            "JSON Schema of the action's inputs. To let people run the action from Slack "
            "with /lodge, add x-slack-form beside properties: label (24 characters), "
            "record_label, ask (up to ten of {name, label, optional, choose: <object type "
            "to pick from>}), and values for inputs already known, where {{today}}, "
            "{{record}} and {{<asked input>}} are filled in. Every required input must be "
            "asked for or given a value. It needs a Slack connection on Main that may send. "
            "On a branch, people try it by typing /lodge and the branch's name."
        ),
    },
    "allowed_source_states": {"type": "array"},
    "resulting_state": {"type": "string"},
    "approval_policy": {
        "type": "object",
        "description": (
            "requires_approval, allow_auto_execute, required_role "
            "(viewer|editor|admin: minimum grade to act on runs), "
            "review_decisions, revision_state, approver_roles (role ids or "
            "keys; only holders may approve/reject), allow_self_approval "
            "(false: the proposer cannot approve their own run), "
            "review_agent_output (agent_task only; true holds what the agent "
            "reports for a reviewer before anything is written)."
        ),
    },
    "side_effect_kind": {"type": "string"},
    "enabled": {"type": "boolean"},
    "event_payload": {"type": "object"},
    "trigger_kind": {
        "type": "string",
        "enum": list(RULE_TRIGGER_KINDS),
        "description": (
            "state_entered fires when an object arrives in a state. "
            "state_dwell fires when it has sat there past "
            "threshold_seconds -- it anchors on an object already in a "
            "state and so can never START anything. schedule is the "
            "cold start for work that comes neither from inbound data "
            "nor from a person. zone_entered / zone_exited / zone_dwell "
            "are the same three shapes over a GEOFENCE rather than a "
            "state: they fire when an object's position crosses into a "
            "named zone, back out of it, or has sat inside past "
            "threshold_seconds. The object the rule targets is the "
            "OCCUPANT (the truck, the container), not the fence, so "
            "entity_type is the occupant's type."
        ),
    },
    "trigger_config": {
        "type": "object",
        "description": (
            "state_entered: {state}. state_dwell: {state, "
            "threshold_seconds}. schedule: {schedule (cron), timezone, "
            "optional state to narrow the target set}. "
            "property_changed: {property}. operation_outcome: "
            "{outcome, operation_type_id}. zone_entered / zone_exited: "
            "{geofence_id}, from list_geofences. zone_dwell: "
            "{geofence_id, threshold_seconds}."
        ),
    },
    "boundary": {
        "type": "object",
        "description": (
            "create_geofence only: the zone's ring as a GeoJSON Polygon "
            "or MultiPolygon. Repaired, oriented and bounded "
            "server-side by the same decoder region-select uses."
        ),
    },
    "zone_kind": {
        "type": "string",
        "enum": list(GEOFENCE_ZONE_KINDS),
        "description": (
            "create_geofence only: what being inside this zone MEANS to "
            "the operator. It records intent and is not read by the "
            "containment test, which is the same intersects predicate "
            "for every zone."
        ),
    },
    "geofence_id": {"type": "string"},
    "include_archived": {"type": "boolean"},
    "notes": {"type": "string"},
    "condition": {
        "type": "object",
        "description": (
            "Example: {'property': 'response_due', 'op': 'lt', "
            "'value': {'relative': 'today'}}. Ordered comparisons accept numbers, "
            "ISO dates, timezone-aware ISO datetimes, {'relative': 'today'} in the "
            "rule timezone, or {'relative': 'now'} as an instant."
        ),
    },
    "severity": {
        "type": "string",
        "enum": list(RULE_SEVERITIES),
        "description": (
            "How much a firing of this rule MATTERS, which is separate "
            "from whether it worked. Defaults to warning. The runtime "
            "escalates on its own -- a firing that failed, or a run "
            "that failed, is always shown as critical because the "
            "pipeline could not act and nobody else knows -- so "
            "declare what the SITUATION means, not how bad a breakage "
            "would be."
        ),
    },
    "effect_kind": {
        "type": "string",
        "enum": ["propose_operation", "execute_operation"],
    },
    "parameter_bindings": {
        "type": "object",
        "description": (
            'Operation parameters, each bound to {"literal": ...}, '
            '{"property": "<object property>"}, '
            '{"event": "<field of the event that woke the rule>"}, '
            '{"record": "id"} or {"record": "name"} for the object itself, or '
            '{"linked": {"relationship": "<type>", "property": "<property there>"}} for the '
            "object linked last by that relationship (add direction in to follow it backwards, "
            "or use record id or name in place of property). The rule does not fire for an "
            "object with no such link. This is how a message reaches the person responsible."
        ),
    },
    "execution_adapter": {
        "type": "string",
        "enum": list(OPERATION_ADAPTERS),
        "description": (
            "What runs when the action executes. Adapters never write entity "
            "properties, relationships, or state -- effect_schema effects do. "
            "An action that only changes the graph (enrichment, scoring, "
            "classification, linking) keeps the default 'noop'. 'function' "
            "computes at execution: a project function reads the live target "
            "(and optionally its linked records) and its outputs become "
            "parameters the effects bind, so a recommendation is calculated by "
            "Lodge when the action applies, not trusted from the caller. Other "
            "adapters reach the outside world or hand work to a worker. Effect "
            "kinds such as 'update_target_properties' are not adapters and are "
            "rejected."
        ),
    },
    "adapter_config": {
        "type": "object",
        "description": (
            "For 'function': function_id (a project function defining "
            "run(context), which returns {'outputs': [], 'operation_parameters': "
            "{...}}); output_parameters, the names it returns, declared in "
            "parameter_schema.properties but never in required; optional "
            "graph_snapshot {'relationship_types': [...], 'direction': "
            "'outgoing'|'incoming'|'both', 'max_hops'} to pass linked records. "
            "context['inputs'][0] is always the target record: {'kind': "
            "'operation_target', 'entity_id', 'entity_type', 'canonical_name', "
            "'properties': {...}}. With graph_snapshot, context['inputs'][1] is "
            "{'kind': 'operation_graph_snapshot', 'entities': [{'id', 'entity_type', "
            "'canonical_name', 'properties'}], 'relationships': [...]}. The caller's "
            "parameters are context['settings']. Read these keys directly: context has "
            "no target key. Dry-run the function with an input of this shape before "
            "proposing the action."
        ),
    },
    "effect_schema": {
        "type": "object",
        "description": (
            "Typed graph effects: every entity/relationship/property write "
            "the action performs. Must be shaped "
            "{'effects': [{'kind': ..., ...}, ...]} -- a top-level 'effects' "
            "ARRAY. Unrecognized keys and effect kinds are rejected at authoring "
            "and before execution. An empty object is valid for an action that "
            "does not write graph properties or relationships. Declaring properties "
            "in parameter_schema "
            "does not write them; only an effect does. "
            "To write parameter values onto the action's target entity -- "
            "the common case for enrichment, scoring, and classification -- "
            "use kind 'update_target_properties' with a properties map, and "
            "leave execution_adapter at 'noop'. "
            "upsert_related_entities consumes a non-empty "
            "parameter array, upserts each related entity by a stable identity "
            "property, and creates the declared typed relationship to the target. "
            "When each item also belongs to other existing records, add item_links: "
            "each entry {'relationship_type', 'entity_type', 'item_field', 'match': "
            "'id' or 'property', 'match_property' (for property), optional 'direction' "
            "related_to_linked or linked_to_related, optional relationship_properties} "
            "links every item to the record its item_field names. "
            "Bind fields from each array item with {'item_field': '<name>'}, not "
            "{'parameter': '<name>'}. create_entity accepts a literal state "
            "declared by its operational type; upsert_related_entities takes "
            "'state' (one declared state for every item) or 'state_item_field' "
            "(each item's own). "
            "Entity refs (entity_ref, from_ref, to_ref) are target, entity:<id>, "
            "param:<parameter>, created:<ref>, linked:<relationship>, or "
            "target_property_entity:<property>. update_entity, update_entity_state "
            "and the relationship effects also take refs naming several records: "
            "linked_all:<relationship> (every record linked to the target) or "
            "param_all:<parameter> (every id in an array parameter, declared "
            "'type': 'array'), at most 1000 per run, on one side of a link. "
            "One create_relationship with to_ref param_all:job_ids links the "
            "target to every listed record; delete_relationship the same way "
            "unlinks them. exclude_refs drops records from that set, so "
            "'approve one, reject the rest' is update_entity_state entity_ref "
            "param:winner state approved, then entity_ref linked_all:has_bid "
            "exclude_refs ['param:winner'] state rejected. "
            "Its max_items defaults to 100 and may be set from 1 to 5000. "
            + VALUE_BINDING_GUIDANCE
            + "A property can also record a fact of "
            "the run itself with {'run': '<field>'}, one of id, proposed_by, "
            "proposed_at, approved_by, approved_at, executed_by, executed_at "
            "(user ids as UUID strings, times as ISO 8601); approved_by is the "
            "approver of an approval-gated run, so a sign-off operation writes "
            "signed_by/signed_at with {'run': 'approved_by'} and "
            "{'run': 'approved_at'} instead of asking for a signer parameter. "
            "For counters and scores, use "
            "adjust_target_numeric_properties with an adjustments map of fixed "
            "numeric deltas or parameter bindings so the server applies changes "
            "atomically instead of accepting client-computed totals. For ordering "
            "and assignment swaps, use swap_entity_properties with an entity_ref "
            "and a properties array; the server locks both live entities and swaps "
            "their current values instead of accepting client-computed replacements. "
            "update_entity/update_entity_state take 'state' as a literal state "
            "name, or bound to a run value such as {'parameter': 'next_state'} "
            "(a function's declared output_parameters are parameters). A bound "
            "state may only move the target, requires the parameter to be "
            "declared in parameter_schema, and cannot be combined with "
            "resulting_state; when it resolves to null the whole effect, "
            "including its properties, is skipped. Leaving a terminal state "
            "requires that state in allowed_source_states."
        ),
    },
    "state": {
        "type": "string",
        "description": (
            "For set_object_states with entity_type: the state to put "
            "stateless objects into. Defaults to the type's declared "
            "initial_state, which is almost always what you want."
        ),
    },
    "property_name": {"type": "string"},
    "canonical_value": {"type": "string"},
    "values": {
        "type": "array",
        "items": {"type": "string"},
        "description": (
            "Observed spellings to merge into canonical_value (for merge_property_values)."
        ),
    },
}
