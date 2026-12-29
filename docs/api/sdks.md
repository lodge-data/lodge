# SDKs

## Choose a client

| Client | Use it for |
|---|---|
| Generated client (`@lodge-labs/api-client` for TypeScript, `lodge_api_client` for Python) | Integrations, data engineering, and coding agents. It covers every operation an API key may call, with typed models. Start here. |
| `@lodge-labs/sdk` (hand-written TypeScript) | Running exported App Workspace source outside Lodge, and project-scoped ontology read helpers. |
| `lodge_sdk` (hand-written Python) | Existing integrations only. Not published; do not start new work on it. |

Every API-key request is checked against the reviewed public contract,
whichever client sends it. An operation outside the contract returns `403`
with `This operation is not available to API keys.` The hand-written packages
also carry App Workspace helpers that need the workspace host or a signed-in
session; see [Ontology reads](#ontology-reads) for which ones work with a key.

## Install the client

The generated clients come from `<BASE>/api/public-openapi.json`. This
deny-by-default contract contains only reviewed API-key operations and
annotates every operation with `x-lodge-required-scopes`. TypeScript and
Python therefore receive the same routes, models, and required fields from one
source of truth.

TypeScript: install the published client, generated from the hosted Lodge
contract and versioned with it.

```bash
npm install @lodge-labs/api-client
```

```ts
import { Configuration, OntologyApi } from "@lodge-labs/api-client";
```

For Python or a self-hosted deployment, generate both clients from the matching
Lodge source release:

```bash
scripts/generate-public-sdks
python -m pip install ./sdks/generated/python
```

The script uses OpenAPI Generator 7.14.0 (`typescript-fetch`) and
openapi-python-client 0.29.1 with the checked-in templates. Java 11 or newer
is required for the TypeScript generator; without Java the script uses its
pinned container. The templates and schema preflight preserve closed,
discriminated review responses, including exact literal values and nullable
fields. Use this workflow when regenerating; the stock generators do not
preserve that complete response contract.

The generated client is ordinary package code with no Lodge runtime
dependency. Pin its version like any other dependency, and upgrade (or
regenerate and review the diff) when the deployment's contract changes. Major
versions can change operation signatures and exported types.

TypeScript 5 and Python 4 change the accept/reject review methods to return a
discriminated union. `type: "review_result"` retains every ordinary result
field. `type: "committed_action"` confirms a saved action while withholding
restricted details; do not submit that action again. The old
`DecisionAcceptRead` export is replaced by `AcceptedResolutionReview` and
`CommittedResolutionReview`. Existing HTTP consumers that ignore the added
normal-result tag retain their original fields.

Previously opaque TypeScript composed aliases keep complete raw wire objects
and unknown array elements. Narrow their shapes before reading model-specific
properties. Raw containers retain wire field names and date strings.

## Names

Operations are grouped by tag (`Ontology`, `Data`, `Automation`, `Projects`,
`Resolution`, `Connectors`, `Apps`, `Authentication`) and named
`verb_noun`: `list_*`, `get_*`, `create_*`, `update_*`, plus explicit actions
such as `merge_branch` or `start_pipeline_run`. In Python
each operation is a module, `lodge_api_client.api.<tag>.<operation>`, with
`sync`, `sync_detailed`, `asyncio`, and `asyncio_detailed` functions; models are
importable from `lodge_api_client.models`. In TypeScript each tag is a class
(`OntologyApi`, `DataApi`, ...) with camelCase methods.

| Task | Python | TypeScript |
|---|---|---|
| Create a branch | `api.projects.create_branch` | `ProjectsApi.createBranch` |
| Upload a CSV or Excel table | `api.data.upload_table` | `DataApi.uploadTable` |
| Poll an upload | `api.data.get_ingestion_job` | `DataApi.getIngestionJob` |
| Filter, order, and page entities | `api.ontology.query_entities` | `OntologyApi.queryEntities` |
| Read one time series | `api.ontology.get_entity_timeseries` | `OntologyApi.getEntityTimeseries` |
| Propose an operation | `api.ontology.create_operation_run` | `OntologyApi.createOperationRun` |
| Merge a branch | `api.projects.merge_branch` | `ProjectsApi.mergeBranch` |

Names come from the published contract, not handwritten wrappers. If you
generated a client before October 2026, regenerate it: several operations were
renamed to this scheme (for example `post_operation_run` became
`create_operation_run`, `create_entity_manual` became `create_entity`, and
`merge_project_branch` became `merge_branch`). The HTTP routes are unchanged.

Set the generated client's base URL and bearer token. Add
`X-Lodge-Branch-Id` to its default headers when operating on a branch. Never
put an API key in browser code.

The generated clients can create a branch with `write:branches`, inspect its
changes and commit history, stage individual changes, and commit them. Create
the branch without `X-Lodge-Branch-Id`, then set that header for ontology,
document, and app writes. Review changes before staging and committing.
Merging into Main (`merge_branch`, polled with `get_branch_run`) additionally
needs `merge:branches`, a permission that is off by default and granted per key
by an administrator. Without it an authorized operator runs Check & merge in
Lodge.

Lodge also ships a hand-written TypeScript compatibility package for exported
App Workspace source. It mirrors the workspace host bridge and is narrower
than the generated customer client. Use the generated client for coding agents,
backend integrations, data setup, connector configuration and sync, pipelines,
App Workspace control, and resolution.

The generated customer clients may propose, monitor, execute eligible, and
cancel governed operation runs. They deliberately omit approval, revision, and
bulk-review endpoints: human reviewer decisions remain in Lodge. Auto-execution
belongs only on reversible, deterministic project-data effects; external or
irreversible effects should require approval.

## App Workspace compatibility package

```bash
npm install @lodge/sdk@npm:@lodge-labs/sdk
```

`@lodge-labs/sdk` is the published package. Installing it under the
`@lodge/sdk` npm alias preserves every import in exported App Workspace source.
Applications that do not need source compatibility may install and import
`@lodge-labs/sdk` directly.

For a direct App Workspace lift, keep the source imports and configure their
transport once, before the application renders:

```ts
import { configureAppSdk, listEntities, getNetworkGraph } from "@lodge/sdk";

configureAppSdk({
  baseUrl: "https://lodge.acme.example",
  projectId: process.env.LODGE_PROJECT_ID!,
  apiKey: process.env.LODGE_API_KEY,
  projectBranchId: process.env.LODGE_BRANCH_ID, // omit to read Main
});

const page = await listEntities({ entityType: "player", limit: 100 });
```

The named ontology, operation, asset, network, and capability functions are
the same functions exposed inside App Workspace. `refreshData`,
`publishContext` and `markReady` are intentional no-ops without the Lodge host shell, while
`fetchUrl` uses the external application's fetch implementation. The value
tags (`lodgeRef`, `lodgeDerivedRef`, the `derived*` helpers) render the same
attributes everywhere; `openValueMenu` returns `false` without a Lodge host.

The configured named exports represent one project per JavaScript realm, just
like one embedded workspace. Multi-project servers must use `createAppSdk`
per request or the project-scoped `createClient` namespaces instead of
reconfiguring the module-level binding across concurrent requests.

```ts
import { createClient, ApiError } from "@lodge/sdk";

const client = createClient({
  baseUrl: "https://lodge.acme.example",
  apiKey: process.env.LODGE_API_KEY,
  tenantId: "acme",
});

try {
  const page = await client.ontology(projectId).listEntities({ limit: 50 });
  console.log(page.items);
} catch (err) {
  if (err instanceof ApiError) {
    console.error(err.status, err.body);
  }
  throw err;
}
```

A browser app must not hold an `exk_` key: anyone who opens devtools then holds
a tenant credential. Point `baseUrl` at your own backend instead, let it hold
the project-scoped service-account key and forward `/api` to Lodge, and every
named import works unchanged. Direct browser-to-Lodge access is not the default
even when CORS permits the origin.

`client.getAppWorkspace(workspaceId)` downloads the complete saved source tree,
directory list, dependency map, project binding, and revision for an external
build. It uses the existing governed App Workspace content-read endpoint; it
does not bypass project export controls or return credentials. Materialize the
returned files unchanged and add only the transport bootstrap above.

## Legacy Python compatibility client

This older hand-written client remains for existing integrations. New
integrations should generate `lodge_api_client` from the reviewed public spec
so route and model changes are detected during regeneration.

The package is not on PyPI. Install it from a clone of the Lodge repository:

```bash
pip install ./sdks/python
```

```python
from lodge_sdk import LodgeClient, ApiError

with LodgeClient(
    base_url="https://lodge.acme.example",
    api_key="exk_...",
    tenant_id="acme",
) as client:
    try:
        page = client.ontology(project_id).list_entities(limit=50)
    except ApiError as exc:
        print(exc.status, exc.body)
        raise
```

`base_url` is the host root, without `/api`; every path is composed under it.

### Branch-scoped spatial reconstruction

The Python client can publish entity-owned GLB geometry without bypassing the
normal project, ontology, file, or spatial API boundaries. Set
`project_branch_id` to send `X-Lodge-Branch-Id` on every request, then use the
typed helpers to create or resolve ontology records, upload each complete GLB,
and create one immutable reconstruction revision:

```python
with LodgeClient(
    base_url="https://lodge.acme.example",
    api_key="exk_...",
    tenant_id="acme",
    project_branch_id="branch-uuid",
) as client:
    geometry = client.upload_project_file("project-uuid", "measured-chair.glb")
    revision = client.create_spatial_reconstruction(
        "observed-model-uuid",
        revision_name="Reviewed room reconstruction",
        entities=[
            {
                "entity_id": "chair-entity-uuid",
                "name": "Dining chair",
                "position_m": [1.2, 0.8, 0.45],
                "orientation_degrees": [0, 0, 90],
                "geometry_file_id": geometry["id"],
                "render_mode": "reconstruction_only",
                "confidence": 0.94,
                "evidence": "Fitted to reviewed source-scan triangles.",
            }
        ],
    )
```

`upload_project_file` streams the full file. The reconstruction helper rejects
an empty revision name or entity list locally; the server remains authoritative
for branch visibility, ontology identity, geometry validation, and permissions.
Use `render_mode="reconstruction_only"` for semantic part meshes that decompose
geometry already present in the source model. They remain hidden in Overlay to
avoid duplicate surfaces and become selectable in Reconstruction. Omit the
field for independently visible geometry.

## Ontology reads

Both SDKs carry a hand-written `ontology` module scoped to one project. It is
the same module App Workspace apps import from `@lodge/sdk`. New external code
can use a project-scoped client directly:

```ts
import { createClient } from "@lodge/sdk";

const client = createClient({ baseUrl: "https://lodge.acme.example", apiKey });
const ontology = client.ontology(projectId);

// Server-ordered, projected, cursor-paged: the 40 best rated guards.
const page = await ontology.listEntities({
  entityType: "player_season",
  prop: ["position:eq:G", "season_start:eq:2025"],
  orderBy: "production_composite:desc",
  fields: ["production_composite", "minutes_share"],
  limit: 40,
  includeTotal: true,
});
const rest = await ontology.listEntities({ ...sameOptions, cursor: page.nextCursor });

// Keep broad static metadata without paying to resolve it as time-series data.
const current = await ontology.listEntities({
  entityType: "equipment",
  fields: ["name", "facility", "temperature"],
  snapshotFields: ["temperature"],
  snapshotAsOf: "2026-09-15T00:00:00Z",
});

// One round trip for many entities.
const rows = await ontology.getEntities(ids, { fields: ["position"] });
// Records that still carry a merged-away source id: map them to the live entity.
const resolved = await ontology.resolveIdentifiers("court_metrics_team_id", ["103361"]);
const windows = await ontology.getEntitiesRelationships(ids, {
  relationshipType: "played_for",
  validFrom: "2025-07-01T00:00:00Z",
  validTo: "2026-06-30T23:59:59Z",
});
// A whole neighbourhood in one request, not one relationship read per hop.
const lineage = await ontology.traverseRelationships([coachId], {
  relationshipTypes: ["mentored"],
  direction: "both",
  maxDepth: 6,
});
const season = await ontology.getEntitiesTimeSeriesSnapshot(ids, {
  asOf: "2026-03-01T00:00:00Z",
  propertyNames: ["games_played", "minutes_played"],
  includeSnapshot: false,
  historySummary: {
    start: "2025-08-01T00:00:00Z",
    end: "2026-07-31T23:59:59Z",
    anchorProperty: "games_played",
    valueFields: ["numeric_count", "sum", "min", "max", "last"],
  },
});
```

```python
with LodgeClient(base_url="https://lodge.acme.example", api_key="exk_...") as client:
    ontology = client.ontology(project_id)
    for row in ontology.iter_entities(
        entity_type="basketball_player",
        order_by="production_composite:desc",
        fields=["production_composite"],
        limit=1000,
    ):
        ...
    total = ontology.count_entities(entity_type="basketball_player")
```

Ordering by a `date` property sorts on the instant the value named, so rows
that share a day keep their true order; a value that named only a day sorts by
that day. Rows written before a deployment that stores the instant keep day
granularity until their next write.

Entity pages optionally include bounded canonical relationship summaries using
`relationshipLimit` (TypeScript) or `relationship_limit` (Python), from 0 to 10
per item. The default omits relationships. `relationships_window.has_more`
explicitly reports overflow; use the relationship endpoint to read the rest.
Expansion shares the page's tenant, project, branch, and access context and
batches the links rather than issuing a query per item.

| Method (TypeScript / Python) | Route | API key | Bound |
|---|---|---|---|
| `listEntities` / `list_entities` | `GET /ontology/entities/page` | yes | 200 unprojected full rows; projected or summary reads may request 10,000 rows and report the lower `effectiveLimit` when the 250,000 projected-property-cell budget applies; `cursor` or `offset`, not both |
| `countEntities` / `count_entities` | `GET /ontology/entities/page?include_total=true` | yes | one summary row |
| `getEntities` / `get_entities` | `POST /ontology/entities/batch` | yes | 1,000 ids, request order, rows only: hidden ids omitted, merged ids answered by their survivor's row |
| `resolveEntities` / `resolve_entities` | `POST /ontology/entities/batch` | yes | 1,000 ids; `refs` has one entry per id: `live`, `redirect`, `tombstone` or `not_found` |
| `getOntologyCatalog` / `get_ontology_catalog` | `GET /ontology/catalog` | no | every readable project's entity and relationship types with property definitions and live entity counts |
| `resolveIdentifiers` / `resolve_identifiers` | `POST /ontology/identifiers/resolve` | yes | 1,000 values, request order, merges followed, ambiguous and unresolved reported; see [Identifier resolution](identifier-resolution.md) |
| `searchEntities` / `search_entities` | `GET /network/search` | no | 200 per page |
| `getEntityBrief` | `GET /network/entity/{id}/brief` | no | one brief |
| `listEntityScores` | `GET /network/entity-scores` | no | 500 rows |
| `listRelationships` / `list_relationships` | `GET /ontology/relationships` | yes | 1000 per page |
| `listEntityRelationships` / `list_entity_relationships` | `GET /ontology/entities/{id}/relationships` | yes | 1,000 per page, `validAt` or `validFrom` + `validTo`; a merged id returns the survivor's relationships (`requestedId`, `redirect`), a deleted id raises 410 with its tombstone |
| `getEntitiesRelationships` / `get_entities_relationships` | `POST /ontology/entities/relationships/batch` | yes | 200 ids, 100 relationships each, same valid-time filters; `view: "summary"` omits properties and skips evidence hydration; `refs` answers each requested id (merged ids redirect, deleted ids carry their tombstone) |
| `traverseRelationships` / `traverse_relationships` | `POST /ontology/relationships/traverse` | yes | 200 start ids, 32 relationship types, depth 1 to 8, 5,000 edges; one request for the whole walk, `truncated` and `truncatedReason` when a bound stopped it; see [Relationship traversal](relationship-traversal.md) |
| `listOperationalObjects` / `list_operational_objects` | `GET /ontology/operational-runtime` | yes | 500 per page |
| `getEntity` / `get_entity` | `GET /ontology/entities/{id}` | yes | relationship window 1,000; a merged id returns the survivor (`requested_id`, `redirect`), a deleted id raises 410 with its tombstone |
| `getEntityFacets` / `get_entity_facets` | `GET /ontology/entities/facets` | yes | 100 top values |
| `listPropertyValues` / `list_property_values` | `GET /ontology/entities/property-values` | yes | 200 per page |
| `listEntityTimeSeries` / `list_entity_time_series` | `GET /ontology/entities/{id}/timeseries` | yes | discovery only |
| `getEntityTimeSeries` / `get_entity_time_series` | `GET /ontology/entities/{id}/timeseries/{property}` | yes | 20,000 points, bounded range |
| `getEntityTimeSeriesSnapshot` / `get_entity_time_series_snapshot` | `GET /network/entity/{id}/timeseries-snapshot` | no | all visible timelines at one instant |
| `getEntitiesTimeSeriesSnapshot` / `get_entities_time_series_snapshot` | `POST /ontology/entities/timeseries-snapshot/batch` | yes | 500 ids; complete history requires 1-32 `propertyNames`; bounded summaries may set `includeSnapshot: false` to use the revision-keyed summary projection |
| `queryEntitiesTimeSeriesSummary` / `query_entities_time_series_summary` | `POST /ontology/entities/timeseries-snapshot/batch` (cohort) | yes | 10,000 entities per page; `historySummary.projection.transitions` returns moves between consecutive windows and their counts, rows paged by `nextCursor` up to 25,000 per page; see [Transitions](entity-timeseries.md#transitions) |
| `getEntityLifecycle` / `get_entity_lifecycle` | `GET /ontology/entities/{id}/lifecycle` | no | 200 history rows |
| `getEntityDocumentCitations` / `get_entity_document_citations` | `GET /ontology/entities/{id}/document-citations` | yes | 500 citations (`complete` is false past that); citations of documents the caller may not open are counted in `withheldCount` and left out; a published app's viewers see only the documents the app releases |
| `getEntityComputedValues` / `get_entity_computed_values` | `GET /ontology/entities/{id}/computed-values` | yes | one entity's computed properties; `stale`, `changedInputs` and `rerun` per value |

"API key: no" methods need the App Workspace host or a signed-in session; with
a key they return `403`. For an entity at one instant from a key, use the
batch snapshot with a single id.

Pass `includePropertyStats: false` (`include_property_stats=False`) to the
facets read to return the type rows and property schema without aggregating
observed values. Use `includeProperties: false` (`include_properties=False`)
when only type counts and data age are needed. This skips property reads
entirely and intentionally returns empty `filterable_properties` and
`filter_format` fields. `entity_types` rows carry `count`
and `latest_at` — the newest instant an entity of the type claims for itself
(its bound `valid_from`, else when a sync last touched it), so a dashboard can
show how old each layer's data is.

For relationship traversal or joins, request the summary view. A display name a person set on the entity's profile is what these lighter views show as `canonical_name`, even after a materialization rewrites the underlying column from its source. It retains canonical
endpoint identities, direction, relationship type, and validity dates under the same
visibility rules. Properties, contribution evidence, and lineage are not included in
this explicitly selected projection; use the returned relationship ID with the full
relationship detail read when those details are needed. The default remains `full`.
Pagination metadata is unchanged: a summary view does not truncate the relationship
set or replace continuation reads.

Relationship-type reads respect branch edits: lists return the working definition
instead of its inherited Main definition, and reads or updates using the original
type ID follow that working copy. Deprecating a type on a branch does not expose
the inherited definition again or change Main's definition.

Relationship types can declare up to 32 unique `qualifier_discriminators` through
the governed relationship-type create/update endpoints. Each name must refer to
a declared relationship property. For example, `reporting_year` can distinguish
separate reported facts between the same endpoints without inventing validity
dates. The manual relationship-create endpoint and an operation's
`create_relationship` effect use this configuration: identical
qualifier values reuse the relationship; different values create separate facts.
Missing values are treated as null, and non-finite numbers are rejected. Concurrent
replays are serialized within the tenant, project, branch, endpoint pair, and type.

This configuration does not rewrite existing facts or repair previously collapsed
records. Changing or clearing it changes identity matching for subsequent writes.
Registry callers must supply the governed discriminator fields explicitly; other
projection writers must not assume that configuring the type changes their own
deduplication behavior.

Snapshot batches also accept `historySummary` (`history_summary` in Python)
with `start`, `end`, `anchorProperty` (`anchor_property`), and optional
`groupBy` (`group_by`). Summary batches accept up to 500 explicit entities;
cohort summaries accept up to 10,000 entities and shrink that limit when the
250,000 requested-property cell budget is lower. Both accept 1–64 requested
properties, four grouping properties, and a timezone-qualified window of at
most 366 days. A request may instead include up to 32 named `windows`, each no
longer than 366 days, non-overlapping, and inside the outer `start`/`end` envelope. This is the
efficient path for season, fiscal-period, or other repeated comparisons: one
cohort discovery and packed-series traversal returns summaries labeled by
window key. Include the anchor and grouping properties in `propertyNames`.
Raw history and summary modes are mutually exclusive. `valueFields`
(`value_fields`) projects the aggregate fields returned for each property so
large reads do not transport unused statistics.

The server aligns observations at their exact timestamps, includes timestamps
with a non-null anchor, and groups by the observed dimension values without
carrying values forward. These are observation summaries, not duration-weighted
interval summaries. Each property reports its own observed and numeric counts,
sum, mean, extrema, first/last values, and source-reference IDs. Missing and
non-finite values never become zero. Group timestamps support reconciliation
with the full history. An unrepresentable numeric total fails explicitly.

Property policies and markings apply before aggregation. A hidden anchor or
grouping property suppresses the summary, including its counts. The response
sets `summariesComplete` (`summaries_complete`) only after the full requested
window is read; capacity failures return an error, never partial aggregates.
Clients must check this flag before presenting population-wide comparisons.
Summary reads allow 1,000,000 input points and retain the existing bounded
source-read budget. Batch entities or narrow the window when capacity is
exceeded; do not silently discard the remainder.
The TypeScript SDK (including App Workspace) schedules at most two summary reads
per client at once, in arrival order. Up to 128 additional requests may wait;
exceeding that queue rejects explicitly without sending a request. Ordinary
snapshot reads do not wait behind summaries. This is client-side backpressure,
not a response cache or an automatic retry: server failures remain visible, and
separate clients still share the API's capacity.

Two summary requests may run concurrently per API process. A saturated process
returns HTTP 503 with `Retry-After: 1` rather than queueing unbounded work.

`orderBy` accepts `key` or `key:asc|desc` for a canonical property (typed
through the property index: numbers sort numerically, dates by date) or for
`mention_count`, `name`, `updated_at`, `created_at`. Entities without a value
sort last. Ordering honors access markings and ontology policies the same way
filters do: a caller without clearance for a marked property, or without
`ontology.sensitive.read` for a policy-bearing entity, sees those entities
sorted as if the value were absent, so a value can never be inferred from row
position. A cursor names only the row a page continues after; the server
re-derives the boundary under those same guards, and a cursor minted for one
`orderBy` is rejected for another.

Relationship batches use one canonical relationship query partitioned per
requested entity, followed by bulk visibility and detail reads. Bounded reads
resolve mappings containing the requested relationship type once and skip
bundled observations entirely when none qualify. Stored relationships still
participate normally. Bounded reads
discard historical bundles with no matching endpoint, type, and valid-time
observation before expensive source and entity checks; the exact visibility
and observation predicates still apply to every returned relationship. Supply
the relevant type and date window instead of retrieving an entire history
and filtering it in the app. Snapshot batches scan each DataTable by identity
for the requested time-series values.

Relationship reads preserve an entity's inherited and merged-member links when
it has a branch working copy. Returned endpoints use the visible working-copy
IDs; project relationship filters resolve logical, member, and working-copy
IDs consistently. Archived or inaccessible effective endpoints remain hidden.
If a working copy is merged, inherited links on its logical ID follow the
recorded merge to the live canonical endpoint; the archived copy does not make
those links disappear. This translation remains scoped to the selected branch.
Identity translation uses bounded indexed lookups, not a full branch-ledger scan.

Time-series discovery, snapshots, and history also retain the inherited sources
of branch working copies and their merged members. Coverage dates and cached
values remain attached to their original source references; reads map them to
the requested identity without copying observations or invalidating caches.
Only sources in Main or the selected branch contribute, and an archived
effective identity cannot expand to inherited history.

Combined snapshot/history and summary reads load source references and fresh
cached series once per request. Prepared inputs are restricted to the same
database session, entity/project set, tenant, branch, and requested properties;
they are not shared across requests. Temporal filtering, capacity limits,
property visibility, and disclosure auditing still run normally.

Option shapes (types, UUIDs, ISO dates, unknown keys) are validated locally
before a request leaves; the server owns every numeric bound and answers 422
when one is exceeded, so a cap never has to be changed in three places.

## Operations, assets and the network graph

```ts
const operations = client.operations(projectId);
const run = await operations.applyOperation("dispatch", {
  targetEntityId: entityId,
  parameters: { berth: 4 },
});
// A run the project's policy approved on creation is executed for you.
// Anything else comes back unexecuted, for your own approval routing.
if (run.status === "pending_approval") { /* ... */ }
// listOperationRuns({ status: ["pending_approval", "pending_output_review"] })
// loads every run waiting on a reviewer; a pending_output_review run holds the
// values an agent reported, not yet written.
// listOperationRuns, rejectOperationRun, and getOperationRunEvents work with a
// key. approveOperationRun and requestOperationRunRevision are reviewer
// decisions: they work inside App Workspace as the signed-in viewer and are
// not part of the API-key contract.

const assets = client.assets(projectId);
const lineage = await assets.getAssetLineage("entity", entityId, { depth: 3 });
const avatar = await assets.getEntityAvatar(entityId); // null when there is none

// A photo and the object it belongs to. The file is recorded as the object's
// media evidence, an operational type enters its initial state (so its rules
// run), and an agent-backed operation on the object is handed the file.
const file = await assets.uploadFile(photo); // a Blob or File
const receipt = await operations.createEntity({
  entityType: "receipt",
  name: "Hardware store",
  evidenceFileIds: [file.id],
});

// A document is parsed into pages. Read one page, and check a quote against it
// before citing it: status is "verified", or "mismatch" with found_on_pages.
const upload = await assets.uploadDocument(pdf); // { document_id, status, ... }
const page = await assets.getDocumentPage(upload.document_id, 4); // { text, elements }
const check = await assets.verifyDocumentQuote(upload.document_id, {
  quote: "exact words from page 4",
  pageNumber: 4,
});

// Write a property from that page. The quote is verified again in the same
// transaction; a quote that is not on the page rejects with 422 and writes
// nothing. The property's provenance and citations then name the page and quote.
await operations.assertPropertyFromDocument(entityId, "max_flow_gpm", {
  value: 120,
  documentId: upload.document_id,
  pageNumber: 4,
  quote: "exact words from page 4",
});

const dependencies = await client.network(projectId).getOntologyGraph({
  centerEntityIds: [entityId], layer: "all", hops: 3,
  maxNodes: 5000, maxEdges: 10000,
});
const graph = await client.network(projectId).getNetworkGraph({ maxNodes: 5000 });
if (graph.status === "preparing") { /* the projection is still building */ }
```

| Namespace | Methods |
|---|---|
| `operations` | `listOperationTypes`, `getEntityOperations`, `applyOperation`, `applyOperationById`, `updateOperationRunParameters`, `updateOperationRunTargetProperties`, `listOperationRuns`, `approveOperationRun`, `rejectOperationRun`, `requestOperationRunRevision`, `getOperationRunEvents`, `createEntity`, `assertPropertyFromDocument` |
| `assets` | `getAssetLineage`, `getAssetCitations`, `getAssetUpstreamEvidence`, `searchAssets`, `previewTable`, `getLiveSourceRow`, `getEntityAvatar`, `getFileContent`, `uploadFile`, `getUploadLimits`, `getFileUpload`, `cancelFileUpload`, `uploadDocument`, `getDocumentPage`, `verifyDocumentQuote` |
| `network` | `getNetworkGraph`, `getOntologyGraph`, `getOntologyDependencies` |

`previewTable(tableId, { limit, offset, asOfTransaction })` reads a page of a
table. To read successive pages consistently, use the first response's
`transaction_id` as `asOfTransaction`, advance `offset` by the number of rows
returned, and continue while `has_more` is true. A response without a
`transaction_id` cannot be pinned to a transaction.

`getLiveSourceRow(tableId, keyColumn, keyValue)` reads the current Google Sheets
row behind a registered table and returns values keyed by spreadsheet header.
The caller needs access to every row and column of that table and to the source
connection. The request fails if the sheet moved outside the connection's
selection or its columns changed since sync. Use the returned values as the
expected row on a subsequent write. A Sheets row write accepts
`comparison: "exact"` to detect whitespace changes. Google Sheets does not
provide an atomic compare-and-set across that read and the write.

The Python client names these `upload_file(content, filename=..., content_type=...)`
and `create_entity(entity_type=..., name=..., evidence_file_ids=[...])`. Citing a
file needs project-wide file content access (`asset.read.content`) unless the
caller uploaded every cited file themselves, and only a caller who may propose
operations starts an object's lifecycle.

Evidence follows its record. Without `asset.read.content`, `getFileContent`
(and `getFileUrl` in an App Workspace) still returns a file the caller uploaded,
or one cited as media evidence on an object the caller may read (subject scope,
object policy and markings included). Everything else is the same 404 a missing
file gets, and the project's other files and tables stay closed.

`getFileContent(fileId)` is also a named App Workspace export. It returns
`{buffer, contentType}` through the governed host bridge, so an app can decode
authorized file bytes or append captured video segments without opening direct
network access. Revoke URLs created with `getFileUrl` when they are no longer used.

Byte-valued reads (`getEntityAvatar`, `getFileContent`, `getNetworkGraph`) do
not raise on the statuses that are answers rather than failures: a 202 means
the network projection is still building, a 404 means the entity has no
avatar. Each is surfaced as a result to branch on.

Four App Workspace surfaces are deliberately workspace-only and have no
client equivalent, because they act on the workspace shell rather than on
project data: `capabilities`/`describe`/`call`, `publishContext`,
`markReady`, and `refreshData`. `fetchUrl` is also workspace-only; it exists because the
preview frame runs under `connect-src 'none'`, and an external app calls
`fetch` directly.

## Access changes

An agent can set up record-level access through either SDK, MCP or Lodge's
in-app agent (`manage_record_access`), always with a person approving. Both
clients expose `client.access(projectId)` (`client.access(project_id)` in
Python). The module is not part of the App Workspace sandbox: an app never
drafts access to its own data.

| Step | TypeScript | Python | Route |
|---|---|---|---|
| Read the whole setup | `getSetup()` | `get_setup()` | `GET /api/admin/access/projects/{id}/setup` |
| Check a draft | `validateChange(draft)` | `validate_change(draft)` | `POST .../change-sets/validate` |
| Save it for approval | `draftChange(draft)` | `draft_change(draft)` | `POST .../change-sets` |
| Read its preview | `getChange(id)` | `get_change(id)` | `GET .../change-sets/{change_id}` |
| One person after the change | `explainChangeForPerson(id, kind, principalId)` | `explain_change_for_person(...)` | `GET .../change-sets/{change_id}/people/{kind}/{id}` |
| One record after the change | `explainChangeForRecord(id, recordId)` | `explain_change_for_record(...)` | `GET .../change-sets/{change_id}/records/{record_id}` |
| Who sees what now | `whoSeesWhat(request)` | `who_sees_what(**request)` | `POST .../who-sees-what`, then `GET .../who-sees-what/{job_id}` |

The setup document lists dimensions with their keys, every rule with a plain
English description, roles with their capabilities, members with their roles,
person-record links, and the project capabilities a grant rule can require.
Each rule also carries `input_approval`. A rule that reads record content, such
as a grant that follows linked records, gives nobody access until a person
approves what it reads. `state` is `approved`, `in_review`, `missing` or
`not_needed`, and `sources` lists the active mappings that produce the
relationships a linked-record grant follows.

A draft is a title, a summary and a list of operations. Each operation names
what it does with an `op` tag: `create_dimension`, `rename_dimension`,
`delete_dimension`, `create_key`, `rename_key`, `delete_key`, `create_rule`,
`update_rule` (with the `expected_version` from the setup), `delete_rule`,
`create_role`, `update_role`, `delete_role`, `set_member_role`,
`remove_member`, `set_person_links`, `approve_rule_inputs` and
`revoke_rule_inputs`. Give a created object an `id` when a later operation in
the same draft refers to it. Rule definitions use the same schema as the rules
editor.

Approving a change also approves what its data-reading rules read: the records
as they are today, and the current revision of each mapping that produces a
relationship a linked-record grant follows. The preview's `inputs` list says
so in plain English for each rule. Use `approve_rule_inputs` for a rule saved
earlier without approval.

`validateChange` runs the operations exactly as approval would and undoes them,
so a draft that validates is refused at approval only if the project changed in
between. `draftChange` saves the draft and posts an approval card in Lodge. Send
an `idempotency_key` so a retry returns the first draft instead of a second
card. Reusing a key for a different draft is refused with 409.

The preview runs on the access worker. Read the change until
`preview.status` is `succeeded`. Its `people` list says, for each person and
kind of record, how many they see before and after and exactly which records
they gain and lose. `warnings` flags someone losing everything, an
administrator being restricted, a rule matching no records, and a rule giving
nobody access. The live `whoSeesWhat` summary also returns `warnings` for every
data-driven grant that gives nobody a key right now, with the reason, such as
"no approved input yet". The spot
checks give each answer a one-line reason, so an agent can confirm its own
draft before telling a person it is ready.

Approving, rejecting and reverting are human-only. They are not in the public
API, an API key or service account is refused, and the generic card answer
cannot approve a change. After approval, `whoSeesWhat` with the change's id
compares live access with the preview and reports any person whose records
differ. Keys need `read:access` to read and `write:access` to draft, and the
key owner needs the matching access capabilities (`access.rules.read`,
`access.rules.write`, `access.check`).

## What both SDKs share

| Feature | Behavior |
|---|---|
| Auth | `apiKey` → `Authorization: Bearer ...`; cookie auth via `omit`/`include` credentials |
| Tenancy | `tenantId` → `X-Tenant-Id` header on every request |
| Errors | Non-2xx → `ApiError(status, message, body)`; the `body` is the parsed JSON |
| Timeouts | Default 30s; over-budget surfaces as `ApiError(504, ...)` so callers branch on status uniformly |
| 204 | Returned as `null`/`None` so awaiting `delete()` doesn't have to special-case |

## When to use the SDK vs raw fetch

| Use the SDK when... | Use raw HTTP when... |
|---|---|
| You're writing a long-lived integration | You're poking at an endpoint no namespace covers yet |
| You want types | You're shelling out from a one-off script |
| You want auto-retry on timeout | You need a non-standard transport (custom proxy, SSE consumption) |

Both SDKs expose `client.request(method, path, ...)` / `client.get/post/...` shortcuts that reach any route directly, useful while a surface has no namespace method yet. Paths include the `/api` prefix.

## Operational app reads

Custom app workspaces expose `listOperationalObjects` through `@lodge/sdk`. Use it for queues, directories, and profiles that need operational state, open actions, related people or organizations, and avatars. The server assembles those fields in bounded batch queries and returns normal pagination metadata; do not rebuild the projection with a `getEntity` request for every row.

Both clients expose the same project endpoint at `GET /api/ontology/operational-runtime`. Entity list responses also include `avatar_url`, and relationship windows report an exact `total` separately from the returned page.

## Where to read more

- [Errors](errors.md) — uniform error shape both SDKs surface
- [Authentication](authentication.md) — the auth methods the SDKs negotiate

### Resumable broadcast uploads

`assets.uploadFile` uses the same SHA-256-verified chunk uploader as native
App Workspace apps and the Library. It supports `folderId`, `signal`,
`resumeSessionId`, `onSession` and `onProgress`; completion waits for durable
worker safety checks. `getUploadLimits()` reports the effective server ceiling,
up to 50 GB with Azure Defender configured. Parts, quarantine and completed
files stay in Blob Storage; no host payload files are required. See
[large file uploads](file-uploads.md) for resume verification, progress,
cancellation and deployment controls. Published app transports retain their
separate supported surface.
