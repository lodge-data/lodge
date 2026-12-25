# `@lodge-labs/sdk` — TypeScript client for the Lodge HTTP API

Hand-written TypeScript client for the Lodge HTTP API. A small core (`createClient`, `ApiError`) plus four project-scoped namespaces: `ontology`, `operations`, `assets`, `network`.

Those namespaces are the same modules App Workspace runs, bound to HTTP here and to the host bridge there. Exported workspace source keeps its named imports; configure the external transport once before rendering it.

## Install

```bash
npm install @lodge/sdk@npm:@lodge-labs/sdk
```

The npm alias deliberately preserves the `@lodge/sdk` module name used by App
Workspace source, so exported applications do not need import rewrites. New
code that does not need source compatibility may install and import
`@lodge-labs/sdk` directly.

To build a tarball from a checkout instead:

```bash
git clone https://github.com/lodge-data/lodge.git
cd lodge/sdks/typescript
npm ci
npm run build
npm pack
npm install @lodge/sdk@file:./lodge-labs-sdk-*.tgz
```

## Usage

### Your own app, with your users' existing sign-in

Register the app in the project's **Apps & API access** to get its app id
(`lapp_...`, safe to ship in browser code) and set how its users sign in
(Supabase, Auth0, Clerk, Firebase Auth, Cognito, OpenID Connect, or your own
backend). Then read as the signed-in user:

```ts
import { createLodgeClient } from "@lodge-labs/sdk";

const lodge = createLodgeClient({
  baseUrl: "https://lodge.example.com",
  appId: "lapp_...",
  getToken: async ({ forceRefresh }) => {
    if (forceRefresh) await supabase.auth.refreshSession();
    return (await supabase.auth.getSession()).data.session?.access_token ?? null;
  },
});

const page = await lodge.ontology.listEntities({ entityType: "athlete", limit: 50 });
const viewer = await lodge.getViewer(); // { signedIn, subject, claims, linkedRecords }
```

The user's token is sent as `Authorization: Bearer`, never a cookie or an API
key. A refused token is refreshed once (`forceRefresh: true`) and the read
retried once. See `docs/api/public-apps.md` for the full setup.

### Lift an App Workspace into an external application

Keep the workspace's existing imports:

```ts
import { configureAppSdk, listEntities } from "@lodge/sdk";

configureAppSdk({
  baseUrl: "https://lodge.acme.example",
  projectId: process.env.LODGE_PROJECT_ID!,
  apiKey: process.env.LODGE_API_KEY,
  projectBranchId: process.env.LODGE_BRANCH_ID, // omit to read Main
});

const players = await listEntities({ entityType: "player", limit: 100 });
```

Only the bootstrap is new. Named ontology, operation, asset, network, and
capability imports have the same signatures as they do inside App Workspace.
`refreshData`, `publishContext` and `markReady` resolve without work
externally because there is no Lodge preview cache or host shell to update. `fetchUrl` uses the
external application's own fetch implementation rather than Lodge's governed
preview proxy. The value tags (`lodgeRef`, `lodgeDerivedRef` and the
`derived*` helpers) render the same attributes externally, and
`openValueMenu` returns `false`: there is no Lodge host to show the source
menu.

The named-export bootstrap is intentionally one project per JavaScript realm,
matching one App Workspace preview. A multi-project server must use
`createAppSdk(options)` per request or `createClient().ontology(projectId)`;
it must not reconfigure the module-level binding between concurrent requests.

Run this bootstrap on a server. For a browser application, point `baseUrl` at
your own backend and omit `apiKey`; that backend should keep the project-scoped
service-account key and forward `/api` to Lodge. Never put an `exk_` key in a
browser bundle.

To materialize the exact saved workspace, call
`client.getAppWorkspace(workspaceId)`. It returns the complete `source_files`,
`source_directories`, dependency map, project binding, and revision; write
those files into the external project without modifying their contents, then
add the bootstrap above. The response is governed by the same app-read and
project export controls as the Lodge editor.

### Project-scoped client

```ts
import { createClient, ApiError } from "@lodge/sdk";

const client = createClient({
  baseUrl: "https://lodge.acme.example",
  apiKey: process.env.LODGE_API_KEY,
  tenantId: "acme", // required for admin endpoints in multi-tenant SaaS
});

try {
  const page = await client.ontology(projectId).listEntities({ limit: 50 });
  console.log(page.items);
} catch (err) {
  if (err instanceof ApiError) {
    console.error(err.status, err.body);
    return;
  }
  throw err;
}
```

## What's where

```
sdks/typescript/
├── package.json
├── tsconfig.json
├── src/
│   ├── index.ts               # Public surface
│   ├── app.ts                 # 1:1 App Workspace named exports + bootstrap
│   ├── client.ts              # createClient + request()/requestBinary()
│   ├── errors.ts              # ApiError
│   ├── transport.ts           # The seam the namespaces are written against
│   ├── ontology.ts            # Shared with App Workspace
│   ├── operations.ts          # Shared with App Workspace
│   ├── assets.ts              # Shared with App Workspace
│   ├── network.ts             # Shared with App Workspace
│   ├── access.ts              # Access change sets; not in the App Workspace sandbox
│   └── value_refs.ts          # Value tags for the source menu; shared with App Workspace
└── README.md
```

## Access changes

`client.access(projectId)` reads a project's access setup, drafts a change for
a person to approve, and checks who would see what before asking. A draft
changes nothing. A person approves, rejects or reverts it in Lodge, so the SDK
has no method for those, and an API key cannot call them.

```ts
const access = client.access(projectId);
const setup = await access.getSetup();
const draft = { title: "Coaches see their own athletes", operations, idempotency_key: "coach-scope-1" };
const check = await access.validateChange(draft);
if (!check.valid) throw new Error(`Operation ${check.operation}: ${check.error}`);
const change = await access.draftChange(draft);
// Read it again until change.preview.status is "succeeded", then spot check.
const theo = await access.explainChangeForPerson(change.id, "user", theoId);
// After a person approves, confirm live access matches the preview.
const live = await access.whoSeesWhat({ view: "summary", changeSetId: change.id });
```

See [docs/api/sdks.md](../../docs/api/sdks.md#access-changes) for the flow and
[docs/auth/data-access.md](../../docs/auth/data-access.md#changes-drafted-by-agents)
for what approval does.

## Adding a surface

The namespace modules are written by hand against `transport.ts`, not
generated. There was once a code-generation step here; it was removed because
its output was never committed, so the `Generated.*` re-export dangled and the
package did not compile.

To cover a new route:

1. Add the method to the relevant namespace module, taking its transport from
   the module's `create*` factory.
2. Mirror it in `sdks/python/lodge_sdk/`, same name in snake_case, same route,
   same result shape.
3. If App Workspace apps should reach it, add the route to `ALLOWED_ROUTES` in
   `frontend/src/modules/app-workspace/appApiProxyBridge.ts`, with
   `readOnly: true` only for POST reads. A module method with no route there
   works externally and is refused inside the sandbox.
4. Export the named function from `app.ts`. The frontend parity test fails if
   an embedded root export is absent from the external package.

## Notes

- **Auth.** Pass `apiKey` for any non-cookie context. Cookie auth works too — omit `apiKey` and the SDK includes credentials with each request (only useful for same-origin browser builds).
- **Tenancy.** The `tenantId` option becomes the `X-Tenant-Id` header on every request. Required for admin endpoints in multi-tenant SaaS deployments.
- **Errors.** All non-2xx responses raise `ApiError`, which carries `status`, the server's machine-readable `code` (`detail.code`) and `retryAfterMs`; branch on those, not on the message. Summary reads (`queryEntitiesTimeSeriesSummary`, `getEntitiesTimeSeriesSnapshot` with `historySummary`) retry a 429/502/503/504 for up to two minutes, honoring `Retry-After`. A `summary_projection_unavailable` response is raised immediately because retrying cannot make it available. The `body` field is the parsed JSON, usually FastAPI's `{detail: string}` shape, with richer structured payloads on endpoints that document them.
- **Timeouts.** Default 65s per request, configurable via `timeoutMs`. The gateway gives a request 60s and the server stops its database work at 55s with a retryable 503, so the default outlasts both and the client hears the server's answer instead of abandoning work still running. Timeouts surface as `ApiError(504, ...)` so callers can branch on status uniformly, and are never retried: the request may still be running.
- **Retries.** A 429 or 503 naming `Retry-After` is retried up to three times (`retry`). A 429 always: the server sends it before doing any work. A 503 only when repeating is safe: GET and PUT, a POST that only reads, or a write carrying an `Idempotency-Key`. A POST, PATCH or DELETE without one is never repeated, because a 503 can follow committed work. `applyOperation(name, { idempotencyKey })` sends the key, and a retry with the same key returns the original run instead of executing again.

## Relationship-filtered directories

When a cohort was selected using timeline snapshots or other governed reads,
pass its complete canonical IDs as `relatedEntityIds`. The SDK sends that
selection in a read-only POST body to `/ontology/entities/page`, keeping the
same filters, cursor and access controls as GET. An empty list matches nothing.
IDs do not bypass visibility checks. Request-body limits apply; oversized
selections are rejected, never silently truncated. `relatedProp` filters static
indexed properties, not timeline snapshots, and must not be substituted for a
timeline-derived cohort.

Use `validAt`, or `validFrom`/`validTo`, with `relationshipType` to select
relationships active at an instant or overlapping a time window. Supply
timezone-qualified ISO dates. Open-ended relationships remain eligible when
they overlap the requested window. Either window bound may be omitted; that
side is unbounded. When an instant and a window are both supplied, both filters
must match. These filters apply before pagination and
totals, including compact source-backed relationships; clients need not fetch
every endpoint's relationship list to discover a dated cohort.

`ontology.listEntities` supports `search`, `relationshipType`,
`relationshipDirection` (`outgoing` or `incoming`), `relatedEntityType`, and
`relatedProp`. Outgoing lists the source entities of matching relationships;
incoming lists their targets. Related filters apply to the opposite endpoint.
For example, when gender is stored as an indexed static property, list people
who coach women's teams with:

```ts
await ontology.listEntities({
  entityType: "person",
  relationshipType: "coaches_team",
  relatedEntityType: "basketball_team",
  relatedProp: ["gender:eq:FEMALE"],
  search: "Smith",
  fields: ["fullname"],
  orderBy: "name",
  limit: 50,
  includeTotal: true,
});
```

Filtering and deduplication happen before pagination and totals. The query uses
the active ontology revision, including source-backed bundled relationships,
and excludes unreadable relationships and endpoints. Follow `nextCursor` when
`hasMore` is true; a page is not the complete directory. Property filters require
canonical property definitions and indexed values, as with ordinary entity pages.

## Projected directories with time-series values

Pass `snapshotAsOf` with a nonempty `fields` projection to read each page's
time-series values in the same request as the entity directory:

```ts
const page = await ontology.listEntities({
  entityType: "equipment",
  fields: ["status", "temperature"],
  snapshotFields: ["temperature"],
  snapshotAsOf: "2025-02-01T00:00:00Z",
  limit: 1000,
});
```

The timestamp must include a timezone, and `view` must be `full` (the default).
Projected and summary pages may request up to 10,000 rows. The response's
`requestedLimit` and `effectiveLimit` expose any reduction required by the
250,000 projected-property-cell response budget, so complete readers can
continue explicitly.
Use `snapshotFields` when only part of the static projection is temporal. It
defaults to `fields` for compatibility. Each item retains its static `properties` and separately returns
`timeseries_snapshot: { as_of, values }` using the existing snapshot value
format. Temporal values never overwrite static properties. Only requested
snapshot fields are read; entity visibility, property policy, and markings also
govern snapshots.
The option works with both ordinary GET pages and relationship-selected POST
pages. Follow `nextCursor` while `hasMore` is true to read the complete directory.
An empty snapshot does not establish that an entity has no historical data.

## License

Apache-2.0.

### Complete time-series histories

`getEntitiesTimeSeriesSnapshot(ids, { asOf, propertyNames, includeHistory: true })`
returns `historiesComplete: true` and each item's `histories`, keyed by property.
Histories contain all observations, including expired and overlapping intervals;
`asOf` still controls the accompanying latest-value snapshot, not history range.
Each point retains `timestamp`, `value`, and native validity/observation dates.
The default call remains a latest-value snapshot without histories.

History requests require 1–32 property names and accept up to 500 entities.
Native histories are read in a batch; table-backed histories use the normal
time-series reader. Requests exceeding 20,000 points or 64 table read windows
fail explicitly with HTTP 400; retry with fewer entities or properties. No
partial history is labeled complete. Project access, content-read policy, entity
visibility, property policy, and markings apply to every returned history.
A property the caller may not read is absent from the response, never masked or
replaced with a placeholder; callers must treat a missing property as unknown,
not as empty.

## Typed dependency traversal

`network.getOntologyDependencies` follows typed, directional rules over the built
canonical graph and returns identities, relationship IDs and state membership,
without layout coordinates or entity property hydration. App Workspace exposes
the same call as the named `getOntologyDependencies` import.

```ts
const dependencies = await client.network(projectId).getOntologyDependencies({
  entityIds: [materialId],
  rules: [
    { state: "root", relationshipType: "consumes", direction: "inbound", nextState: "usage" },
    { state: "usage", relationshipType: "parent", direction: "outbound", nextState: "root" },
  ],
  layer: "all",
});
const records = await client.ontology(projectId).getEntities(
  dependencies.nodes.map(node => node.id),
  { fields: ["part_number", "quantity"], includeAll: true },
);
```

Every entity/state pair is expanded once, so converging paths and cycles do not
repeat work. Terminal states have no outgoing rule. `entityTypes` on a rule can
restrict its destination type. Nodes and relationships are permission-checked
before traversal; a hidden bridge cannot expose downstream records. A missing graph,
or one built for another entity-resolution revision, returns 409; `projection_fresh`
is false when records changed after it was built. Node, edge or depth limits return 413 rather
than an incomplete impact answer. The defaults are 5,000 nodes, 10,000 edges and
24 steps; the maximums are 10,000 nodes, 20,000 edges and 32 steps. At most 32
states and 64 rules are accepted. Relationship valid-time intervals are not a
traversal filter; inspect the returned relationship IDs and effective BOM data
when computing date-sensitive demand.
