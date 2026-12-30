# Skill: Live scrape — Lodge implementation contract

Synchronize recurring, historical, or bulk public source families into the
canonical Lodge ontology. Use this for refreshes, change monitoring,
historical traversal, directories, rosters, listings, filings, public feeds,
or other repeatable collections. Use `enrichment` for identity-intensive
one-record investigations.

## 1. Define the synchronization contract

Establish canonical entity types and stable IDs, required facts and
relationships, historical coverage, refresh frequency, material-change and
notification criteria, source families, population/geography, and evidence
requirements. Ask only when a choice materially changes the result.

Do not create source-shaped ontology types or generic fact/value properties.
Synchronization writes into the same semantic schema as enrichment.

## 2. Read real capability schemas, never rediscover with help

The generated schemas are authoritative for the current project and agent run.
Before calling a capability through `execute_shell`, inspect:

```text
.lodge/capabilities.json
.lodge/capabilities/<capability-name>.json
```

Each per-capability file contains the exact `name`, `description`, and JSON
Schema under `parameters`, including required fields, enums, and limits. Read
the specific files needed for the plan—for example:

```text
.lodge/capabilities/search_project_assets.json
.lodge/capabilities/query_project_sql.json
.lodge/capabilities/control_workflow_automation.json
.lodge/capabilities/control_transform_workspace.json
.lodge/capabilities/control_ontology_workspace.json
```

Parse those JSON files directly with Python, `jq`, `rg`, or `sed`. Do not call
`lodge help`, repeatedly list `lodge tools`, or guess a remembered schema. If a
schema changes, the generated file wins over this playbook. Invoke a delegated
capability with:

```text
lodge call <capability-name> --json '<object matching parameters>'
```

When a named tool is directly available, call it directly using its supplied
tool schema rather than routing it through shell.

## 3. Inspect the existing project and ontology

Use `search_project_assets`, `get_corpus_profile`, `query_project_sql`,
`query_ontology`, `traverse_ontology`, and
`control_ontology_workspace(action="list_table_mappings")` to determine:

- canonical IDs and schema already present;
- existing sources, DataTables, mappings, connectors, and workflows;
- time-series and valid-time relationship coverage; and
- gaps, duplicates, failures, and schema drift.

Reuse canonical assets and semantic concepts.

## 4. Prove each source family before automation

Use `web_search`, then open pages with `firecrawl_scrape`, which is always
available and needs no key. `firecrawl_search`, `firecrawl_map`, and
`firecrawl_extract` exist only where a crawler is set up; their absence is
never a reason to stop or to ask for an upload. Follow the links in each
page to find indexes, other years, and detail pages. Inspect:

- one current page;
- one historical page when available;
- a pagination or index boundary;
- a missing or exceptional record;
- a renamed, moved, or archived page; and
- a multi-record page when applicable.

Work one unresolved target at a time. Do not discover mechanics through a bulk
crawl, connector run, guessed URL grid, or Cartesian target/year expansion.
Assign every target to a verified family recipe or an evidence-backed
exception before building the workflow.

## 5. Persist the verified source registry

Maintain one registry with:

```text
source_family_id, publisher, base_url, source_kind,
canonical_identifier_rule, discovery_entrypoint, record_url_rule,
pagination_rule, historical_traversal_rule, date_semantics,
update_behavior, coverage_start, coverage_end, known_exceptions,
verified_examples, last_verified_at, status
```

The registry describes reusable mechanics, not ontology facts. Store explicit
exceptions instead of forcing them through a false universal rule.

## 6. Define the extraction recipe

For each source family, record record boundaries, identity fields, semantic
fact and relationship mappings, effective-time fields, observation-time rule,
source locators, normalization, deduplication keys, disappearance semantics,
material-change rules, and failure classes.

Keep source identity, canonical identity, effective time, observation time,
evidence locator, and normalized value separate. Never manufacture effective
dates from retrieval timestamps, URL years, copyright years, or unrelated
dates.

## 7. Build only after discovery is proven

Read `tasks/parser_contract.md` before authoring deterministic extraction.
Inspect the exact generated schemas for `control_workflow_automation`,
`control_transform_workspace`, and any connector capability used. Then build a
bounded, registry-driven pipeline:

1. connector sync lands complete raw source rows (for web pages, the
   `web_pages` connector with a `seed_urls` list or a DataTable URL column; it
   needs no key and stores each page's raw `html`, `markdown` and `links`);
2. deterministic operation parses typed semantic rows;
3. validation refuses empty or implausibly small output;
4. incremental upsert preserves idempotency and cursor state;
5. ontology mapping materializes facts and relationships; and
6. triggers schedule only the already-proven strategy.

Use one registry-driven pipeline, or a bounded pipeline per verified source
family—not one agent loop or node per record. The recurring graph must not own
source discovery. A bounded model extraction step is valid only when variable
prose genuinely requires semantic judgment; it consumes known input rows and
emits validated records inside the pipeline.

## 8. Land raw extraction separately

Persist normalized source rows in stable DataTables:

```text
source_family_id, source_record_id, canonical_candidate_id,
source_url, source_title, publisher, retrieved_at,
source_effective_at, source_locator, raw_excerpt, content_hash,
normalized fields, extraction_status
```

Raw extraction is a source surface. Never map it wholesale into an entity
property bag.

## 9. Resolve canonical identity and provenance

Use stable source identifiers and known canonical IDs first. Inspect candidates
with `query_ontology`, `query_project_sql`, and `traverse_ontology`.

Merge with `correct_ontology_records` only after concrete shared identifiers
prove identity:

```json
{
  "entity_merges": [{
    "keeper_entity_id": "<canonical UUID>",
    "victim_entity_id": "<duplicate UUID>",
    "evidence": "Concrete identifiers proving shared identity"
  }]
}
```

Leave ambiguous candidates unresolved. Attach exact source rows with
`attach_entity_sources`:

```json
{
  "assignments": [{
    "entity_id": "<canonical UUID>",
    "source_asset_kind": "datatable",
    "source_asset_id": "<source table UUID>",
    "source_locator": {
      "identity": {
        "source_family_id": "<family>",
        "source_record_id": "<record>"
      }
    }
  }],
  "extract_facts": false
}
```

## 10. Append temporal facts through native time series

Create semantic observation DataTables and map them with
`control_ontology_workspace`:

```json
{
  "action": "create_table_mapping",
  "workspace_id": "<workspace UUID>",
  "datatable_id": "<semantic observation table UUID>",
  "mapping_config": {
    "entity_type": "person",
    "identity_columns": ["canonical_id"],
    "aggregation": "time_series",
    "name_column": "person_name",
    "property_mappings": [],
    "time_series_properties": [{
      "property": "location",
      "value_column": "location",
      "timestamp_column": "effective_at",
      "value_type": "string"
    }]
  }
}
```

Materialize the returned mapping ID with
`action="materialize_table_mapping"`, then wait for the returned run ID with
`await_background_work`.

Append observations; never overwrite history. Deduplicate by canonical ID,
semantic property, effective time, normalized value, and source identity.
Preserve conflicting independent observations. Derive current state from the
latest supported observation; never use scalar `current_*` or `is_current`.

## 11. Synchronize temporal relationships with valid-time joins

Use normalized relationship rows:

```text
canonical_id, target_organization_key, relationship_kind, role,
valid_from, valid_to, source_record_id, source_url
```

Configure `relationship_mappings`:

```json
{
  "relationship_type": "affiliated_with",
  "join_table_id": "<relationship rows UUID>",
  "source_columns": ["canonical_id"],
  "join_source_columns": ["canonical_id"],
  "join_target_columns": ["organization_key"],
  "target_datatable_id": "<organization table UUID>",
  "target_mapping_id": "<organization mapping UUID>",
  "target_entity_type": "organization",
  "target_identity_columns": ["organization_key"],
  "unresolved_target_policy": "skip",
  "valid_from_column": "valid_from",
  "valid_to_column": "valid_to"
}
```

### When the source names several targets in one column

A feed often lists the targets a record touches as a JSON array inside a
single column, rather than as separate rows: NOAA alerts carry
`affectedZones`, GDACS carries `affectedcountries`. The connector leaves those
lists as JSON text on purpose, so a scalar mapping compares the whole array
against one target identity and resolves nothing.

Set `source_value_format` instead of building a join table for this shape:

```json
{
  "relationship_type": "affects_zone",
  "source_columns": ["properties_affectedzones"],
  "source_value_format": "json_array",
  "target_datatable_id": "<zone table UUID>",
  "target_identity_columns": ["zone_id"]
}
```

One edge per element. Empty arrays, nulls and blank elements name nothing and
are not errors; repeats collapse. A cell that is not a JSON array is a counted
row failure, so a mapping pointed at the wrong column says so rather than
silently producing an empty graph.

Two constraints: `json_array` takes exactly one source column (a composite
identity cannot fan out, because pairing the arrays elementwise and taking
their cross product are both plausible and mean different graphs), and it
cannot be combined with the join-table form, which already expresses
one-to-many. Reach for the join table when the many-side is its own dataset;
reach for `json_array` when it is a list inside the row.

A disappearance is not automatically an end date. Close an interval only when
the source gives an end, a newer source proves a superseding state, or verified
source-family semantics make disappearance meaningful.

## 12. Detect semantic changes, not page diffs

Compare normalized observations using canonical entity, semantic property or
relationship, normalized value/target, effective/valid time, and source
identity. Classify new or corrected observations, affiliations, roles,
locations, awards, activities, source deletions/unavailability, and extraction
failures. Ignore layout, navigation, whitespace, and unrelated text changes.

Define material activity against the user's purpose. An activity observation
should include:

```text
canonical_id, activity_type, effective_at, observed_at,
organization_id, normalized_label, source_identity,
confidence, notification_status
```

It is temporal data, never a static summary property.

## 13. Notify only after all gates pass

Notify only when the record resolves to one canonical entity, the source was
opened successfully, the observation is new under the deduplication key, the
change meets explicit materiality rules, temporal interpretation is valid, the
exact evidence locator remains attached, and confidence clears the configured
threshold. Never notify from snippets, namesakes, raw page diffs, or extraction
failures.

## 14. Make every run durable and resumable

Persist:

```text
run_id, source_family_id, registry_version, started_at, completed_at,
cursor, records_discovered, records_opened, records_extracted,
records_resolved, observations_added, relationships_added,
alerts_emitted, records_skipped, failures, retry_state, status
```

Checkpoint at traversal boundaries. A failed page must not invalidate
successfully processed pages.

## 15. Verify, then schedule

Use `query_project_sql`, `query_ontology`, `traverse_ontology`, and
`control_ontology_workspace(action="list_table_mappings")` to verify source
coverage, bounded traversal, canonical identity, deduplication, temporal
ordering, valid-time relationships, exact provenance, semantic schema, alert
reconciliation, and explicit failures.

Run the parser twice; the second run must not duplicate records. Prove the
drift guard fails loudly on non-matching input. Reconcile observed page counts
with emitted rows.

Only then schedule the same bounded strategy. Pin or record registry,
extraction-recipe, and ontology-schema versions; cadence; retry and alert
policies; traversal bounds; owner; and failure destination. A scheduled run
executes the established contract—it never rediscovers source mechanics.

Re-run source-family discovery when identifiers, layout, pagination, archives,
coverage, schema, duplicate rates, or alert quality change. Update and verify
the registry and recipe before resuming bulk synchronization.

## Public X/Twitter feeds

Use the RSS/Atom connector and validated feed pattern
`fxtwitter.com/{handle}/feed.xml`, not Firecrawl against profile HTML. Validate
that the response is RSS/Atom XML with real entries, stable IDs, canonical post
links, usable publication times, and no provider-error, whitelist, login, or
empty-feed sentinel. A second sync must not duplicate `(feed_url, entry_id)`.
HTTP 200 and well-formed XML alone do not prove the feed works. Report actual
lookback coverage; a public feed is not proof of a complete X archive.
