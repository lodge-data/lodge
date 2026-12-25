# Lodge API Reference

External developer documentation for integrating with Lodge. The API follows REST conventions; a read-only [GraphQL gateway](graphql.md) is available alongside for composed queries.

## Quick start

1. **[Get an API key](getting-started.md)** — admin issues a key for your user or for a service account.
2. **[Authenticate your request](authentication.md)** — `Authorization: Bearer exk_...` plus optional `X-Tenant-Id`.
3. **Hit your first endpoint** — `curl <BASE>/api/auth/me` returns your identity.

## Topic map

| Topic | What it covers |
|---|---|
| [Getting started](getting-started.md) | First request, base URL, auth header, tenant context |
| [Drive Lodge from a coding agent](coding-agents.md) | Project-scoped setup, generated clients, connectors, pipelines, apps, durable resolution runs, and operational rules |
| [Coding-agent operating prompt](coding-agent-prompt.md) | Ready-to-paste ontology, ingestion, resolution, operations, and app workflow |
| [Guided setup and decision cards](guided-setup.md) | Read a project's setup goal and progress, and ask the person a question they answer in Lodge |
| [Authentication](authentication.md) | Cookie + JWT, bearer keys, OIDC, SAML, SCIM, MFA (TOTP/WebAuthn) |
| [Service accounts](service-accounts.md) | Machine identities — creation, scopes, key issuance, rotation |
| [Webhooks](webhooks.md) | Subscription, delivery, signature verification |
| [External pipeline triggers](external-automation-triggers.md) | Signed inbound events that start pipelines |
| [External-task comparisons](external-task-comparisons.md) | Compare terminal spatial outcomes against one immutable world snapshot |
| [GraphQL](graphql.md) | Read-only query endpoint with complexity + rate limits |
| [SDKs](sdks.md) | Generated TypeScript and Python clients |
| [Entity sources](entity-sources.md) | Attach exact source units to resolved entities and extract cited facts |
| [Text-mention linking](text-mention-linking.md) | Link headlines and advisories to the entities they name, deterministically, on a schedule |
| [Spatial-proximity linking](spatial-proximity-linking.md) | Link placed entities to the entities within a radius of them, deterministically, on a schedule |
| [Spatial placement reviews](spatial-placement-reviews.md) | Append evidence-backed acceptance, rejection, or revision decisions to immutable frame-transform claims |
| [Spatial uncertainty](spatial-uncertainty.md) | Quantified SE(3) transform uncertainty, conservative propagation, and explicit unknown states |
| [Governed engineering verification](engineering-verification.md) | Requirement-bound criteria, verified evidence, human disposition, and refresh detection |
| [Entity brief](entity-brief.md) | What an entity touches, what is active around it, and a named-parts score, read from the ontology |
| [Identifier resolution](identifier-resolution.md) | Map source identifiers to the live entity that answers to them, following identity-resolution merges |
| [Relationship traversal](relationship-traversal.md) | Walk a lineage, org chart, or supply chain transitively in one request, with depth and edge bounds reported |
| [Entity time series](entity-timeseries.md) | Append sparse point or interval observations and read native timelines |
| [DataTable versions](datatable-versions.md) | Inspect exact row counts and restore a historical table as a new version |
| [SQL transform inputs](sql-transform-inputs.md) | Select input columns while preserving complete rows and snapshot evidence |
| [Errors](errors.md) | Status codes, error shapes, retry guidance |
| [Rate limits](rate-limits.md) | Per-key, per-principal, per-endpoint caps |
| [Public embeds](public-embeds.md) | Snapshot and interactive graph capability URLs, security, and telemetry |
| [Network analysis](network-analytics.md) | Reader-specific preparation, progress, cancellation, and exact paged graph counts |

## OpenAPI

Customer integrations use `<BASE>/api/public-openapi.json` and
`<BASE>/api/public-docs`. That deny-by-default contract includes only reviewed
API-key operations and declares the required scopes for each operation. The
full application schema at `/api/openapi.json` also contains browser and
operator routes and is not a customer SDK input. See [SDKs](sdks.md).

File promotion at `POST /api/projects/{project_id}/files/{file_id}/promote`
remains synchronous by default. Interactive user sessions may request
`defer_processing=true` for document conversion: a `pending` response includes
`job_id`, and the original scanned file is already saved. The uploader can read
progress at `GET /api/jobs/{job_id}` and cancel at
`POST /api/jobs/{job_id}/cancel`. Retrying promotion after failure or
cancellation creates a new job. Background conversion does not accept API-key
or service-account authority; those callers retain the synchronous path.

Type selectors can request `GET /api/ontology/entities/facets` with
`include_type_counts=false&include_properties=false` to discover every readable
record type without counting the project's records. `count` and `latest_at`
are `null` in this mode. Hidden, archived, other-branch and retired merged
records do not contribute type names; readable types without schema metadata
remain available. Omitting `include_type_counts` retains the exact,
permission-filtered aggregate response.

Workspace listings can request `include_avatars=true` with
`include_asset_details=false` to include uploaded or property-bound avatar URLs
without loading other asset details. Avatar URLs remain subject to asset access.

## Versioning

Lodge versions the API surface by stability:

- **Stable** — endpoints under `/api/projects`, `/api/documents`, `/api/tables`, `/api/auth/*`, `/api/api-keys`, `/api/scim/v2/*`, the GraphQL `Query` root. Breaking changes ship in a major release with at least one minor's deprecation notice.
- **Internal** — routes absent from `/api/public-openapi.json`, regardless of
  path. Some resolution routes retain an `/api/admin/*` path for compatibility
  but are stable when they appear in the reviewed customer contract.
- **Experimental** — anything tagged `(experimental)` in the OpenAPI description. May change without notice.

## Project branch scope

The Lodge workbench uses the internal `X-Lodge-Environment-Id` request header
while an operator is inside a project branch. Live requests omit the header and
cannot list, read, or mutate branch-owned assets, workspaces, lineage,
approvals, ontology runtime state, or pipeline runs. A branch-scoped request
may inherit branchable Main inputs and add records owned by that branch, but
cannot see another branch's records; writes to inherited Main records are
rejected. Exact branch runtime state such as ontology approvals never blends
with Main.
Conversations, messages, agent goals, and chat tabs are intentionally
cross-branch: changing or deleting a branch must not hide or delete a person's
conversation. Live run status, cancellation, steering, approvals, and
conversation-scoped egress grants follow that same conversation across a
checkout. Tabs attached to a retired branch are closed while the transcript
remains available. The server validates that the selected branch belongs to
the current project and tenant, so clients must never treat the header as an
authorization boundary by itself.

Native browser media elements cannot attach custom headers. For authenticated
`GET` and `HEAD` requests to a project file's `/content` route only, clients may
send the same selected branch as `?branch_id=<uuid>`. The server applies the
same project, tenant, active-branch, and asset-access checks as the header path;
conflicting header and query values are rejected.

## Pipeline run status and saved results

`GET /api/admin/pipelines/runs` defaults to complete run reads. The internal
editor uses `include_details=false` for initial rendering and status polling.
That projection returns lifecycle status, attempts, and timestamps with
`details_loaded=false`; it excludes saved counts, errors, inputs, outputs, and
service identity. Project, branch, and run-audience checks still apply.
Opening a run's results uses the full run reader, which verifies current access
to its saved snapshot evidence. The editor loads the selected run after drawing
the graph and loads complete historical reports when their view opens. A pending
run is labeled queued until a worker starts it. Database deadlocks and lock waits
retry as infrastructure contention, including transforms whose progress marker
already committed. The retry retains the actual attempt count and prior progress;
ordinary transform failures still follow the configured retry limit.

## Operational state visibility

The internal operational runtime reports `state_visibility` as `accessible` or
`withheld`. When protected properties prevent reading an object's state mirror,
`state` is `null`, its display name is `Unavailable`, and `state_context` is empty.
Clients must not substitute the type's initial state or offer operations from that
value. A readable object that has never entered its state machine still reports
the declared initial state without creating a state row.

Geographic state and history responses identify withheld objects explicitly and
omit their state, transitions, and actions. Scheduled rules and resource selection
also exclude objects whose current state is unavailable.

## Branch review and preparation

Internal branch control endpoints authorize the branch named in the URL,
independently of the workspace checkout header. `GET /api/admin/pipelines/branches/{id}/changes`
accepts `limit` (1–100), `offset`, `search`, `state`, `kind`, and an optional
`commit_id` belonging to that branch. `has_more` exposes pagination; whole-branch
counts are nullable, and `has_staged`/`has_uncommitted` are indexed existence
checks. `checks_deferred=true` means readiness has not been evaluated, never
that merge validation passed. `GET .../branches/{id}/commits` pages history.

`POST .../branches/{id}/merge-runs` accepts `stage`, `unstage`, `commit`, `revert`,
`merge`, or `delete`; `commit` requires `message`. A selective `revert` requires
`message`, the reviewed `expected_commit_id`, and 1–20,000 distinct `change_ids`.
It rejects staged or subsequently modified selections, preserves source data
and prior commits, and atomically writes an audited successor without those
entries. The run report retains the exact selection and resulting commit IDs.
The accepted run exposes progress and
cancel through the branch-run endpoints. Whole-branch staging is batched and
retains completed batches on cancellation. Commits and Main promotion are atomic.
New merges retain the source branch as read-only; explicit deletion is recoverable.
When a merge moves protected access inputs, the worker checks the signed-in
operator's current authority for those records.

## Lineage bundle downloads

`GET /api/assets/{kind}/{asset_id}/lineage-bundle.zip` exports an authorized
asset and its reachable lineage as a ZIP with a manifest. The file for each
reachable asset contains its canonical content: authored app source, model
contracts, operation inputs and results, complete video workspace transcripts
and annotations, and original video bytes from the linked stored file. Ontology
workspace settings are included; linked ontology records are separate assets.
The manifest reports any asset whose content could not be read or would exceed
the requested `max_bytes` cap. Callers should inspect those entries before
treating a bundle as complete.

## Distribution

The API and SDKs are governed by the customer's contract and the private Lodge
distribution terms for that engagement.

### Entity network previews

The Network section on an entity profile requests a neighborhood of up to 500
entities and 6,000 relationships. A **Preview** label identifies a partial window;
**Explore network** opens the full network tools. Failed or timed-out requests
show **Retry**.

`GET /api/network/graph?space=projection&include_totals=false` returns the same
policy-checked window while omitting `total_entities`, `total_relationships`, and
`communities_detected`. It avoids counting the entire project for a bounded
preview. `returned_nodes`, `returned_edges`, window limits, and projection status
remain available. Omission also applies when a missing or stale projection blocks
rendering. The default `include_totals=true` retains caller-visible project totals.
Geographic requests do not support `include_totals=false`.

### Graph color discovery

`GET /api/network/color-properties` reports each declared property's color
compatibility without scanning graph values. Its optional `distinct_count` is
`null` during discovery. Selecting a property builds the legend from the actual
rendered values, including explicit overflow buckets for large categorical
vocabularies. Numeric ramps, invalid-type refusals, and access controls apply
independently of value cardinality.

## Dependency traversal

`POST /api/ontology/dependencies?project_id=…` is a read-only typed traversal.
The body contains `entity_ids`, `start_state`, `rules`, `layer`, `max_nodes`,
`max_edges` and `max_hops`. Each rule names a `state`, `relationship_type`,
`direction` (`inbound` or `outbound`), `next_state` and optional `entity_types`.
The result contains minimal `nodes`, canonical `edges`, `states`, a projection
signature, `complete: true` and `projection_fresh`. It walks the current branch's built graph layer;
`projection_fresh` is false when records changed after that layer was built.
No layout, labels, properties or project totals are hydrated. Content export
controls, project capability, entity visibility, subject scope, mandatory
markings and relationship object policies apply before each frontier expands.
Disclosure and policy decisions are audited. Project-scoped API keys may use
this read. A missing projection, or one built for another entity-resolution revision or
layout, returns 409; incomplete bounded traversals return
413. Apps should fetch only the needed properties for returned identities using
`/ontology/entities/batch`.

### Merged and deleted entity ids

An entity id never stops answering. `GET /api/ontology/entities/{id}` for an
entity that was merged into another returns the surviving entity with
`requested_id` (the id asked for) and `redirect: true`. For an entity that was
hard-deleted it returns `410` with the tombstone in `detail`: `code`
`entity_deleted`, `reason`, `successor_id` (null unless the caller can read it)
and `deleted_at`. Removing an entity with `DELETE` archives it, so it keeps
answering as itself.

The entity read also returns `project_id`, the project that owns the record.
It can differ from the `project_id` the request named when the id belongs to
another project the caller can read, so a client that holds only an id can
link to the record in its own project. A published-app viewer gets `null`.

`POST /api/ontology/entities/batch` returns `items` (the readable rows in
request order, then the survivors of merged ids) and `refs`, one entry for every
requested id in request order. `status` is `live`, `redirect` (`entity_id` is
the survivor), `tombstone` (`reason`, `successor_id`, `deleted_at`) or
`not_found`. An id the caller cannot read is `not_found`, the same answer as an
id that never existed. A redirect is followed only to a survivor the caller can
read.

Every read of one entity by id follows the same rules: the entity routes
(`/ontology/entities/{id}` and its `/relationships`, `/timeseries`,
`/timeseries/{property}`, `/timeline`, `/lifecycle`, `/operations`,
`/property-sources` and `/properties/{name}/provenance` reads) and the network
reads (`/network/entity/{id}`, `/network/neighbors/{id}`, `/network/entity/{id}/brief`,
`/network/entity/{id}/timeseries-snapshot`). A merged-away id is served by its survivor and a
deleted id answers `410` with its tombstone. `GET /ontology/entities/{id}/relationships`
returns the survivor's `entity_id` with `requested_id` and `redirect`, like the entity read.
`POST /ontology/entities/relationships/batch` and `POST /ontology/entities/timeseries-snapshot/batch`
resolve each requested id the same way and return `refs` (one entry per id, in request order, with
the batch route's `live`, `redirect`, `tombstone` and `not_found` statuses). `items` answer for
the survivors of merged ids and omit deleted and unreadable ones.

Reads that select by ids in a request body resolve them the same way, once per request: the entity
page's related cohort (`POST /ontology/entities/page`), `POST /ontology/relationships/traverse`
start ids, and the map reads `POST /network/geo/tracks`, `/network/geo/object-states` and
`/network/geo/object-state-history`. A merged-away id reads as its survivor, and a deleted or
unreadable id selects nothing. These responses do not carry `refs`, because they return no per-id
status.

### Reading another project's ontology

A person who can read project A reads A's types and entities from any project in the
same tenant. Nothing is imported or referenced, so there is no attach or detach step and the
`/projects/{id}/ontology/library-refs` routes no longer exist. Address the owning project:
pass its `project_id`, or call a by-id route without one and the entity's own project is used.

`GET /api/ontology/catalog` lists the entity and relationship types of every project you can
read, grouped by owning project (`projects[].entity_types` and `projects[].relationship_types`),
with each type's property definitions. Entity types carry `entity_count`, the live entities of
that type you can read: merged-away members and archived entities are not counted, and records
your access does not admit are not counted either. `entity_count` is `null` for a project whose
types you may list but whose entities you may not read. The catalog covers one tenant, yours or
the one named by `X-Tenant-Id`, and answers `400` when neither is known. It reads each project's
Main branch whatever branch the request carries.

A read of a project other than the selected branch's project uses that project's Main. The
`X-Lodge-Branch-Id` header names a branch of one project, so a request that addresses another
project with `?project_id=` (or a `/projects/{id}/...` path) while sending it answers `404`
with "Project branch not found in the addressed project". Omit the header to read that
project's Main.

### Progressive entity cards

`GET /api/network/entity/{id}?project_id=…` keeps its full response by default.
For a card's first paint, `include_relationships=false&include_metrics=false`
returns the same authorized entity fields without scanning its incident edges.
An omitted relationship window is `null` with an empty `relationships` array;
omitted metrics have `status: "omitted"` and `graph_projection` is `null`.
The lightweight read does not check graph freshness or enqueue a recompute.
Neither omission means the entity has zero connections. Fetch the normal detail response when connections are shown.
Graph cards reuse the metrics already present on their authorized graph node.

Unread notification counts include every currently visible unread in-app
delivery across project branches. Read history and email deliveries do not
contribute. The server groups unread scopes and batches asset marking and
ownership checks while rechecking current access on each request.


Signed-in users can list selectable notification activity with
`GET /api/notifications/subscriptions/event-types`. The static catalog includes
individual event values, labels, descriptions, and categories from the domain-event
registry. Subscription create and patch bodies accept `verb_patterns` with
`include` and `exclude` arrays; exclusions always win and an empty include array
means all activity. Both self-serve and administrator subscription editors support
inline editing in Notification settings.

`GET` and `PATCH /api/users/me/notification-preferences` read and merge the signed-in
user's account-wide `muted_categories`, `muted_events`, and
`mention_notifications_enabled`. Omitted fields are preserved; empty arrays clear
mutes. Categories and events must exist in the event catalog (unknown values return
422). Account-wide mutes override all project subscriptions, including future
projects and system administrators, for inbox visibility, unread counts, event
dispatch, and queued email/Slack delivery. Updates are audited; history is retained.

### Pipeline canvas graph

`GET /api/admin/pipelines/definitions/{id}/graph` returns the full graph by
default. The editor requests `view=canvas` for the complete node contracts,
dependencies, and triggers needed by its canvas and step inspectors. In that
view, supporting `asset_lineage_edges`, `materializations`, `warnings`,
`sensors`, `output_datatables`, and `ontology_contracts` are empty and their
expensive supporting lookups are skipped. The pipeline profile requests
`view=full` and retains the complete supporting evidence. No stored evidence
is removed or truncated by a canvas read.

### Project deletion jobs

`DELETE /api/projects/{project_id}` returns HTTP 202 with a durable deletion job,
including `id`, `status`, `phase`, `completed`, `total`, and `records_deleted`.
It requires `project.delete`, Main scope, and the existing IRB/export write policy.
Repeated requests return the active job instead of starting another cascade.
Poll `GET /api/projects/deletions/{id}`; use `POST .../{id}/cancel` to stop and
`POST .../{id}/retry` to resume failed or cancelled work. Controls preserve tenant,
project capability and API-key project restrictions. After project removal, only
the initiator or a system administrator in the permitted tenant scope can reach
the retained job. Cancellation before the database commit rolls back project
removal. Cancellation after commit pauses storage cleanup; the project stays
removed and Retry continues from the complete stored manifest. The maintenance
queue must have a running consumer.
