# Merging the Operations workspace into Ontology Studio

Lodge has two workspaces that edit the same objects through two different UIs
and two different agent tools. This document records what overlaps, why the
merge is one atomic change rather than a sequence, and the migration that
carries existing workspaces across.

## Why

Foundry keeps object types, link types, action types, and functions together
in Ontology Manager. Actions are part of the ontology there, not a separate
product. Lodge split them because operations grew out of pipelines, not
because the domain divides that way, and the split has produced three real
duplications.

### 1. Two editors write the same rows

`OperationsObjectInspector` and Ontology Studio's `SchemaSection` both create
and update entity types, and both do it against the same endpoints:

| | Operations | Ontology Studio |
|---|---|---|
| create | `POST /admin/entity-types` (inline `apiFetch`) | `POST /admin/entity-types` (`schemaApi.createEntityType`) |
| update | `PATCH /admin/entity-types/{id}` | `PATCH /admin/entity-types/{id}` |
| delete | `DELETE /admin/entity-types/{id}` | `setEntityTypeDeprecation` |

Two clients, one API. Editing an object type in one workspace leaves the
other's view stale.

### 2. Two agent tools make the same write

`control_operations_workspace.create_operational_object` and
`control_ontology_workspace.create_entity_type` both call
`create_type_definition`. The operations version hardcodes
`stratum=STRATUM_OPERATIONAL`; the ontology version takes `stratum` as a
parameter and already accepts `operational_config`. The ontology action is
strictly more capable -- it also carries `geo_binding`, `defer_geo_placement`,
and `color`.

An agent choosing between them is guessing. Per the standing rule that agent
confusion is a product defect rather than something to prompt around, this is
the defect.

### 3. Neither workspace is coherent on its own

The split is not define-vs-use; both workspaces straddle it.

| | Definition-level | Instance-level |
|---|---|---|
| Ontology Studio | `schema`, `library`, `setup` | `curation`, `runs` |
| Operations | `model`, `actions`, `rules`, `map`, `validation` | `runtime` |

Validation appears in both. Entity instances appear in both (`runs/entities`
and `runtime`).

## Target shape

One workspace, two modes -- the same split already applied to Operations:

- **Operate** -- object instances with their lifecycle, approvals, curation,
  runs
- **Build** -- object types, properties, relationships, actions, rules,
  validation, library, setup

## Why this is one change, not a sequence

Deleting the operations agent tool while the workspace kind still registers a
`control_tool_factory` for it leaves the registry pointing at nothing. The
kind cannot be retired while the API router, locator grammar, and lineage
capability registry still declare it. Every intermediate state is broken, so
the retirement lands as one commit.

The one piece that *is* separable, and shipped first, is the Operate/Build
restructure inside Operations, because it leaves both workspaces working.

## Blast radius

33 backend files outside tests and migrations:

- **Registry** -- `core/registry/workspaces/operations.py` and `__init__.py`,
  `core/registry/state_schemas.py`
- **Agent** -- the whole `core/agent/operations_workspace/` package (1,825
  lines), plus `workspace_capabilities/{__init__,registry,summaries}.py`,
  `workspace_capabilities/definitions/operations.py`, `tool_previews.py`, and
  the two `ontology_workspace` files that reference it
- **Assets** -- `modules/assets/types.py`, `modules/assets/registry.py`
- **Locators** -- `modules/asset_locators/{format,operations,references,validation}.py`
- **Lineage** -- `modules/lineage/capability_registry/{assets,controls,workspaces}.py`
- **API** -- `api/workspaces/operations.py`, `api/workspaces/settings_guard.py`,
  `app_routers/data_workspaces.py`, `api/research/seed.py`
- **Model** -- `models/workspaces/operations.py`
- **Other** -- `modules/ontology/operations/workspace_settings.py`,
  `modules/provenance/mutation_gateway.py`

Plus 23 frontend files and the test suites for each.

## Agent tool consolidation

Actions to move into `control_ontology_workspace`:

| Operations action | Disposition |
|---|---|
| `create_operational_object` | **delete** -- `create_entity_type` with `stratum="operational"` already does this |
| `update_operational_object` | **delete** -- same, via `update_entity_type` |
| `create_relationship_type` | **delete** -- already present on the ontology tool |
| `update_relationship_type` | **delete** -- already present |
| `create_operation_type` | move |
| `update_operation_type` | move |
| `execute_operation` | move |
| `create_rule` | move (`control_rule_actions.py` moves wholesale) |
| `list_rules` | move |
| `set_rule_enabled` | move |
| `simulate_rule` | move, keeping its read-only contract |
| `create_workspace` / `update_settings` | **delete** -- workspace-generic, already present |

`control_ontology_workspace/control_tool.py` is 1,053 lines before any of this
lands, so the moved actions go into their own modules
(`rule_actions.py`, `operation_type_actions.py`) and the dispatch table is
extracted rather than grown in place. Adding behavior to an already-oversized
file without a reduction is a blocker under the repository rules.

## Migration

`operations_workspaces` and `ontology_workspaces` are structurally identical
-- `project_id`, `project_branch_id`, `name`, `description`, `settings_json`,
`created_by`, timestamps, `archived_at`, `tenant_id`. **No table has a foreign
key to `operations_workspaces`**, and the only unique index on
`ontology_workspaces` is its primary key. There is no `(project_id, name)`
uniqueness, so a name collision after the copy is not an error.

That makes the migration a row copy that **preserves the original id**:

1. `INSERT INTO ontology_workspaces SELECT ... FROM operations_workspaces`,
   keeping `id` unchanged.
2. Rewrite `asset_kind` from `operations_workspace` to `ontology_workspace`
   everywhere it appears. Because ids are preserved, `asset_id` stays valid
   and nothing needs remapping.
3. `DROP TABLE operations_workspaces`.

Step 2 is the one that must not miss a table. 27 tables carry an `asset_kind`
column:

`agent_project_assets`, `asset_comments`, `asset_custom_field_schemas`,
`asset_custom_field_values`, `asset_embed_tokens`, `asset_glossary_terms`,
`asset_health`, `asset_materializations`, `asset_notes`, `asset_permissions`,
`asset_provenance_operations`, `asset_share_links`, `asset_tags`,
`asset_unit_provenance`, `asset_versions`, `collab_documents`,
`data_quality_rules`, `domain_events`, `notification_subscriptions`,
`notifications`, `pipeline_run_outputs`, `project_asset_pins`, `quality_runs`,
`realtime_connections`, `retention_policies`, `tenant_share_agreements`,
`user_asset_bookmarks`

Enumerating those by hand invites missing one, and a missed table silently
orphans references rather than failing loudly. The migration should therefore
drive the rewrite off `information_schema` and log the affected row count per
table, so the result is auditable rather than assumed.

`asset_unit_provenance` additionally carries `source_asset_kind`, and several
ontology tables carry `source_asset_kind`; those need the same rewrite.

### Existing data

The staging verification database holds 8 existing operations workspaces
(2 customer-workflow workspaces plus 6 seeded demo worlds: `Truck breakdown
operations`, `Aircraft disruption operations`, `Milk pickup operations`,
`Order risk operations`, `Convoy readiness operations`, and `operations`).

It also carries live polymorphic references: 9 `domain_events` rows and 28
`asset_health` rows with `asset_kind='operations_workspace'`.

That database is at alembic `0363` against a head of `0426`, so it needs a
63-migration upgrade before it sees any of this. Verify the merge against a
restored copy of it, not against a fresh database -- a fresh one has none of
the rows the migration exists to carry.

Production must be counted the same way before the migration runs.

## Verification

- Restore a staging copy of the legacy database, upgrade to head, run the
  migration, and assert all 8 workspaces are present as ontology workspaces
  with their original ids, names, and `created_by`.
- Assert zero rows remain with `asset_kind='operations_workspace'` in any of
  the 27 tables.
- Assert the 28 `asset_health` rows and 9 `domain_events` rows still resolve
  to a live workspace.
- Drive an agent through creating an operational object, an action, and a rule
  using only `control_ontology_workspace`, with no internal vocabulary in the
  prompt.
- Confirm old `/operations-workspaces/{id}` routes redirect to the equivalent
  studio route rather than 404ing.
