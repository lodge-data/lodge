# React app workspaces

React app workspaces let a project member build a focused interface over live
Lodge data without leaving the normal workspace system. Create one from the
project workspace menu. Opening an app compiles and runs its current saved
revision in the preview. Select **Edit** to start the browser IDE, change its
TypeScript or JSX files, then select **Run** to save and preview the new
revision.

**Open** shows the app as a tab of the project workbench, with Full screen one
click away. Members who hold `app.read` but not `agent.use` are taken to the
app's own page at `/projects/{project_id}/apps/{app_id}/run` instead, without a
chat conversation. App-only operators use
their own accounts and role permissions for every SDK call. Editing still
requires `app.write` and `app.ide.session`; upload, pipeline execution, and
review actions require their respective capabilities. A published link is not
needed for members to use an app.

Edit mode embeds a session-scoped OpenVSCode Server workbench. Its explorer,
search, TypeScript language service, keyboard commands, and terminal operate on
one real project filesystem, including arbitrary nested files and empty folders.
The workbench follows Lodge's resolved light or dark theme and opens the primary
React entry point instead of OpenVSCode onboarding. Lodge disables marketplace,
account, authentication, remote-tunnel, integrated-browser, and bundled chat
surfaces while retaining source control, diagnostics, diffs, and the sandboxed
terminal.
Run mode gives the full workspace body to the app preview; **Edit** returns to
the same live IDE session without remounting or discarding dirty editor buffers.

## Model source editor

A video events model’s **Code** tab uses the same governed OpenVSCode runtime
as app workspaces. Start from a bundled version or the template. The preparation
state stays visible while Lodge reads the archive; large weight bundles take
longer on the first import. Subsequent editor sessions materialize the saved
text revision without downloading those weights again.

Use **Save** in the Lodge toolbar to flush all editor buffers and persist a new
immutable model source revision. **Run** and **Save as version** perform the same
save before acting. Binary and oversized files remain in the base bundle and
are preserved when a version is built. A conflicting source revision refuses
the save and keeps the editor files intact for review.

Run output is closed initially. Toggle it from the Code toolbar; a submitted run
opens it automatically. Drag its divider to resize it, maximize it, or close it
to return the space to the editor. Model execution remains on the configured
runner. The **Versions** table uses the available pane height and scrolls
internally.

Model editor sessions require `model.train`, current project IRB and export
policy, and an actor-owned session in the exact project branch. The API exposes
create, status/lease renewal, save and close at
`/api/models/{model_id}/ide-sessions`. Status checks renew the same short gateway
authorization lease used by app editing; closing or replacing a session revokes
its manifest. The session table has exactly one target: an app workspace or a
model. The gateway ends canceled HTTP requests immediately, so an interrupted
editor load cannot occupy its event loop indefinitely. Proxied frame policies
allow the exact Lodge parent and the gateway itself, so VS Code's nested
extension host can load while external framing remains blocked.

## Workspace contract

An app is a regular project workspace and asset. It participates in the same
tenant, project, role, branch, search, snapshot, lineage, and archive rules as
the other workspace kinds. Its durable state is:

- a complete, bounded map of UTF-8 source file paths to their contents;
- a directory manifest that preserves empty folders as well as paths implied by files;
- an exact semantic version for every declared npm dependency;
- a monotonically increasing revision used for concurrent-edit detection; and
- ordinary workspace metadata such as name and description.

`package.json` is the IDE-facing dependency manifest. Lodge keeps its exact
dependency versions synchronized with the workspace dependency contract during
materialization and save, so the code the editor describes is the code **Run**
builds. Package versions remain exact; ranges, git URLs, local paths, and moving
tags are rejected.

Browser-compatible npm libraries are supported. Apps may use established UI,
chart, diagram, layout, and utility packages such as `@xyflow/react`,
`recharts`, `d3`, `echarts`, or `chart.js` by declaring an exact version in
`package.json`. Lodge does not maintain a short library allowlist: the compiler
accepts declared packages through its fixed package origin and produces one
self-contained browser bundle. Node-only modules, native addons, runtime remote
imports, and packages that exceed the compiler's module or byte budgets are
rejected. Dependencies still require source review because third-party code runs
with the same project-scoped App SDK access as the rest of the app.

The API stores the complete current source. A successful change also records
the previous state through the shared asset-version mechanism. No generated
bundle is treated as the source of truth.

App source uses ordinary React, TypeScript, CSS, JSON, and npm imports. There is
no Lodge component language. Lodge provides optional virtual modules:
`@lodge/sdk` for governed data, actions, and operator context,
`@lodge/network` for native network/map pane embeds and the same
packed-network parser used by Lodge's binary/GPU network surfaces,
`@lodge/maps` for a dedicated map, `@lodge/video` for reviewing project video
and audio, and `@lodge/layout` for the sidebar frame of a multi-section app.
None of them belongs in `package.json`.

`@lodge/sdk` also exposes the agent shell's capability protocol through
`capabilities()`, `describe(name)`, and `call(name, arguments)`. The server
constructs that catalog from the same executable `Tool` objects and JSON schemas
used by the agent; app authors do not maintain a second endpoint contract.
Only tools on the App Workspace allowlist enter this catalog. Model inference is
an explicitly allowed mutation; operational writes use governed Ontology Actions.
Project scope and caller identity are captured by the parent Lodge session,
never accepted from app source.

Tailwind CSS is built into the browser compiler and does not belong in an app's
dependencies. Static utilities in TypeScript and JSX compile automatically.
Semantic utilities such as `bg-background`, `text-foreground`, `bg-card`,
`text-muted-foreground`, and `border-border` resolve from the same computed
Lodge light/dark tone and tenant branding active when the preview runs. The
opaque preview receives only an allowlisted snapshot of those semantic tokens.
Imported app CSS is emitted after generated Tailwind CSS, so an app can
deliberately override semantic tokens or add custom selectors without replacing
the Lodge default theme.

The preview host also supplies Lodge's compact neutral baseline for ordinary
HTML: typography, inherited border color, dense buttons and form controls,
focus rings, tables, code blocks, scrollbars, text selection, and reduced-motion
behavior. New apps therefore look like Lodge before they add a single custom
rule. App CSS remains later in the cascade, so a deliberately requested custom
visual direction can replace any part of the baseline without a separate theme
API or compatibility mode.

Button, input, select, and textarea defaults apply only to a control with no
`class` attribute. A control with classes is styled by those classes on top of
Tailwind's preflight, so `border-b-2` draws only a bottom border and a button
with no background class stays transparent. The compiler emits these defaults
after preflight and before the utilities and app CSS
(`appControlBaseline.ts`), because the generated Tailwind CSS is unlayered and
order decides between equal selectors. Disabled dimming and the focus ring
apply to every control at one pseudo-class of specificity, so a utility such as
`opacity-75` or `outline-none` still replaces them.

Plain single-select dropdowns reserve space for an inset chevron. Multi-select
lists and forced-color dropdowns keep the browser's native indicator. Use
`<details><summary>Title</summary>…</details>` for a disclosure with a trailing
chevron. Classless tables get a framed edge, a muted `thead` and a tinted
`tbody` row for `aria-selected="true"`. Use a class on the table or disclosure
to supply its own presentation. Published bundles pick up compiler changes
when rebuilt and republished.

The MCP `apps` instructions and successful app source writes include the same
styling rule that Lodge's in-product agent receives. Review the source findings
after every write, then inspect the saved revision in light and dark mode.
Use the app's actual pane width to check for overflow and clipped controls.

An app source update through the API or the MCP `update_app_workspace` tool
checks the changed JavaScript and TypeScript files before saving. A syntax
error returns HTTP 422 with the file, line, and column. The current revision
stays in place, so the caller can correct the patch and retry against that
revision. Use the preview to verify module resolution and runtime behavior.

Source review recognizes generated utilities from
`backend/modules/app_workspaces/tailwind_utilities.json`, the vocabulary of the
same Tailwind design system the compiler builds with. A class counts as a
utility only when its value fits the root (a number, fraction, theme color,
named value, or arbitrary value), so a custom name such as `tab-panel` with no
CSS rule is still reported. After a Tailwind upgrade or a change to the Lodge
theme, regenerate it with
`npx vitest run src/modules/app-workspace/appTailwindVocabulary.test.ts --update`
from `frontend/`.

An approved `control_app_workspace` `run_preview` command reloads and compiles
the exact saved revision named by the command in the active app workspace. It
does not save the already-open IDE session, which may predate an agent edit.
Running remains an
operator-gated control because mounting project-authored code can invoke
governed operations. Runtime diagnostics are trustworthy only when their
reported revision matches the saved workspace revision. The cache accepts a
report only when it is at least as new as the stored report, so a late older
iframe cannot overwrite current evidence. Lodge rejects revision-mismatched
reports and withholds the
console, rendered text, counts, and screenshot from stale reports instead of
presenting old output as evidence about new source; a current build failure is
reported even when no preview iframe starts.
A `run_preview` call answers with the report itself when a page already has the
app open, waiting at most 15 seconds. `run_after: true` on an edit saves it, runs
that revision and answers the same way, and is approved as the run it asks for.
When no page has the app open, the call returns after about five seconds with the command that
opens it in the chat, and the agent reads the report with
`wait_for_diagnostics`, which also waits at most 15 seconds.

`run_preview` takes `steps`: up to 12 clicks, typed values, choices, key presses
and scrolls the browser performs in the app, in order, before it reports. Each
names what a person would point at, such as a button's words or a field's label.
The report then describes the screen that is left, dialogs included: its text,
the controls it offers, how many pictures loaded or failed, a screenshot, and
what happened to each step. The first step that cannot be done stops the rest
and says what the screen shows instead. An
embedded map or network draws in a frame of its own, so it adds how many records
it holds, the words over it and its own picture, taken once its records have
loaded. The data bridge refuses every write from
a frame opened with steps, for as long as that frame lives, so pressing Approve
approves nothing. After the report the app restarts on its first screen with
writes allowed as usual.

A run does not depend on the chat. `run_preview` queues the revision in Redis,
branch-namespaced beside the diagnostics slot, and every mounted app workspace
the operator can edit claims queued runs through
`POST /api/app-workspaces/{id}/preview-requests/claim` every few seconds while
the page is visible. Only the operator who approved the run can claim it, so
approved app code never starts in a colleague's open tab under the colleague's
identity. The claim is atomic, so one browser runs each request; a
claim that produces no report within its lease can be claimed again, and the
report for that revision clears the request. A run that arrives both through a
live chat block and a claim builds once. When `wait_for_diagnostics` finds no
current report it says what happened to the request in `runtime.state`:
`running_in_browser` and `waiting_for_browser` mean wait again, and
`no_browser_attached` means nobody has the app on screen. The agent then
finishes, links the app and says it has not seen it run; the queued revision
runs the next time the app opens. A chat on screen opens the app itself as soon
as the agent asks for a run, so this is left for chats nobody is looking at.

## Build and preview boundary

The browser IDE runs on a separate sibling origin behind a credential-free
gateway. The API creates a short-lived session bound to the signed-in user,
tenant, project, branch, requested workspace, and source revision, then
materializes that exact revision into a private filesystem. A one-use secret is
placed in the URL fragment, exchanged for a session-path-scoped HttpOnly cookie,
and removed before OpenVSCode loads. The raw credential is never sent in an HTTP
request, referrer, or persisted manifest. OpenVSCode also derives a separate
per-runtime connection token for its client-side handshake. That token must be
JavaScript-readable for the OpenVSCode protocol, but its cookie is scoped to the
same session path. The gateway requires the HttpOnly Lodge cookie independently
on every HTTP and WebSocket request, so the OpenVSCode token cannot authorize a
gateway session by itself and is not a Lodge API credential.

While the editor is open, the Lodge API continuously rechecks the user's
current project role, IRB state, and export policy and renews a one-minute
gateway authorization lease. The isolated gateway terminates access when that
lease lapses, so membership or policy revocation does not leave an eight-hour
editor cookie independently authorized.

The editor pool requires cgroup v2 and has a hard 256-task container PID budget. The launcher
refuses startup and process creation if that budget is missing or larger.
It does not use `RLIMIT_NPROC`, which counts unrelated processes with the same
host UID and can prevent startup on a busy host. CPU, file-size and open-file
limits still apply to each launched process.

Each OpenVSCode process runs inside dedicated bubblewrap PID, IPC, UTS, cgroup,
mount, and network namespaces. After the namespace and mounts are established,
the editor process drops to uid 1000 with an empty capability bounding set and
`no-new-privileges`. It can write only its workspace, private editor state, and
narrow save-control directory.
It receives no Lodge database, Redis, object-store, model-provider, session, or
Docker credentials; it cannot mount the Lodge repository; and its network is
disabled. The public gateway is a separate unprivileged container with all
capabilities dropped. Only the networkless runtime launcher retains the narrow
namespace capabilities required by bubblewrap. The two processes communicate
over a private Unix control socket; the API shares only the session volume, not
an application network.

Selecting **Save** or **Run** first asks the bundled Lodge extension to flush all
dirty editor buffers. The API then scans the complete tree through directory
descriptors, rejecting links, devices, sockets, non-UTF-8 files, path escapes,
case/Unicode collisions, unstable reads, and configured size limits. It saves
through the normal branch-aware app-workspace service with the expected
revision. A conflict never overwrites either side. **Run** compiles only the
complete snapshot returned by that successful save.

The editor compiles in the signed-in browser with `esbuild-wasm`. Direct remote
imports are rejected. Declared packages must use exact versions and are fetched
from the fixed `https://esm.sh` origin during the build. The compiler bounds
module count, concurrent downloads, individual and aggregate download bytes,
cache size, and output size. It rejects builds that retain external or dynamic
runtime imports.

The resulting self-contained bundle runs when the workspace opens or after an
explicit **Run** action.
It runs in a fixed Lodge-owned preview document inside an opaque-origin iframe
with script-only sandbox permissions and a restrictive Content Security Policy.
The parent and preview establish a one-use `MessageChannel` authenticated by a
random nonce. Data requests are accepted only through that transferred
channel. Clicking an external HTTP or HTTPS link opens a separate browser tab,
without an opener or referrer, and leaves the app in place. The host accepts
that navigation only from the connected preview with its current nonce and an
active user gesture. Internal routes, fragment links, and download links retain
their app behavior. This also applies to published apps.

This boundary limits accidental access to Lodge chrome, cookies, and arbitrary
network endpoints. It does not make untrusted JavaScript safe. Code can render
links or navigate its own frame, and code granted project reads can display or
transmit data through user-directed navigation. Review the source and
dependencies before selecting **Run**.

## Live project data and durable actions

The preview has a finite project-scoped API through `@lodge/sdk`. Read methods
include:

- discover, describe, and invoke app-approved agent capabilities, including
  `query_ontology` and `query_spreadsheet_workspace`;
- list available entity types;
- list an ordered, projected, cursor-paged page of entities, count matches,
  and read many entities by id in one request;
- search indexed entity names and aliases across the complete visible ontology;
- list a bounded page of accepted relationships in the selected project branch;
- list one entity's paged relationships with optional valid-time filtering, or
  the first relationship window of many entities in one request;
- list server-hydrated operational objects with state, action status, linked world entities,
  and avatar URLs;
- read one entity by ID;
- fetch one entity's authenticated avatar on demand;
- read project entity facets;
- discover and read bounded entity time series and lifecycle state;
- resolve all visible time-series properties for one entity, or for many
  entities in one request, at an instant;
- read bounded lineage, citations, and grouped upstream evidence;
- preview a table and search assets inside the app's captured project; and
- transfer the existing packed relational or geographic network artifact.

`getNetworkGraph` does not expand the graph into JSON. A ready response carries
an `ArrayBuffer` transferred across the preview channel. Parse it with
`parseNetworkBinaryGraphPacked` from `@lodge/network`; this preserves the packed
typed arrays consumed by GPU renderers. Geographic requests require explicit
viewport bounds. Projection work that is not ready returns a structured
`status: "preparing"` response instead of a fake empty graph.

Use `getOntologyGraph` for a bounded dependency neighborhood. Supply one to
32 `centerEntityIds`, `hops` from one to three, and `layer` as `world`,
`operational`, or `all`. The JSON response includes nodes, canonical projected
relationships, and graph freshness/window metadata. Compact tuple encoding is
the default; set `compact: false` for named node and edge fields. Bounded reads
omit whole-project totals. Check freshness and window
completeness before using it for an operational calculation; a bounded window
is not proof that every dependency was returned. The host always supplies the
app's captured project, regardless of caller query parameters.

Use `getOntologyDependencies` to follow typed, directional relationship rules
in one request (for example material to bill-of-materials line to parent part
to job). It returns `nodes`, `edges`, per-state membership, `complete: true` and
`projection_fresh` (false when records changed after the graph was built), or
fails with 409 (graph missing or built for another revision) or 413 (node, edge or depth budget
exceeded); it never returns a partial answer. Fetch properties for the returned
ids with `getEntities`.

Use `resolveIdentifiers(namespace, values, { entityType? })` to join records
that carry a source identifier (a team id, an account id) to entities. Identity
resolution may have merged the entity that carried an id into a survivor that
holds a different value, so filtering `listEntities` on the identifier property
misses those records; this call follows the merge. It takes up to 1,000 values
and returns one item per value in request order. `status` is `resolved` (one
entity, with `matchedVia` `direct` or `merged_member` and the `mergedMemberIds`
that carried the id), `ambiguous` (several entities answer; all are in
`matches`, so do not pick one silently) or `unresolved` (nobody claimed the id,
or the answering entity is not visible to the signed-in user). Answers come from
the namespace's identifier claims, in the app's project and branch, under the
same visibility rules as `getEntities`. Fetch properties for the returned ids
with `getEntities`. See [Identifier resolution](api/identifier-resolution.md).

Use `listRelationships` when an app needs authoritative ontology links for
tables, directories, profiles, or action counts. Follow `nextOffset` until
`hasMore` is false. Reserve `getNetworkGraph` for packed visualization
projections; it may intentionally contain only the relationship types selected
for that projection.

For an interactive visualization, embed Lodge's native pane instead of building
another renderer. `EmbeddedNetworkPane` occupies the app element's rectangle
and loads the actual graph or map in a nested Lodge-controlled sandbox. The
nested frame is part of the app's own scroll tree, so the renderer moves
atomically with surrounding app content instead of being repositioned by an
asynchronous parent overlay. A private `MessagePort` brokers the renderer's
bounded API requests through the authenticated host; app code receives neither
that port nor session credentials. The app owns the chrome around the pane. It
can retain Lodge's native search field,
relational/map switcher, filters, visual controls, region tools, status,
timeline, search, inspector, and context actions, or hide any of them.
On a map, the footer shows only when a read failed or the data is behind, and
the timeline only when the records have a position history to replay. Set
`status` or `timeline` to `true` or `false` to decide that yourself.

`initialView` selects the first entry in the native `graphs` snapshot shape and
its parallel `pane_states` entry. `controls={false}` produces a canvas-only
embed. For a selective native UI, pass an object with an `all` baseline and
overrides for `viewSwitcher`, `filters`, `styling`, `nodeSize`, `regions`,
`canvasTools`, `status`, `timeline`, `search`, `inspector`, and
`contextActions`. `nodeSize` is the viewer's "Size by connections" toggle; it
follows `styling` unless the app names it. `lockView` prevents commands from
changing the configured relational/geographic mode. `theme` pins the embedded pane to `"light"` or
`"dark"`; by default it follows the operator's Lodge theme, so an app styled
for one mode should always declare it (a light app viewed in dark Lodge
otherwise shows a dark pane around the map). The forwarded ref exposes `command()`, which accepts
single-pane network control fields such as filters, selections, styling, and
`view_mode`.

Nodes and map points draw at one uniform size by default. The `nodeSize`
prop chooses another sizing: `"connections"` sizes each node by how many
relationships it has (size by connections, or degree), and `"pagerank"`,
`"betweenness"`, and `"mention_count"` size by that graph metric. `"uniform"`
is the default. The prop applies with every control hidden, for example
`<EmbeddedNetworkPane nodeSize="connections" controls={false} />`. A mapping
source draws `"uniform"` or `"connections"` (its rows carry no graph
metrics), and one whose mapping declares a numeric size column keeps sizing
by that column. After mount, `ref.command({ node_size: "connections" })` takes the
same values. In Lodge's own network workspace the same choice is the "Size by
connections" toggle, saved with the pane's other view settings.

Clicking a node opens a compact summary card at the click point — name, type,
counts, and key property facts — which is the embed's inspection surface when
the native inspector is hidden. `card` customizes it: one config or
`{ default, by_type: { <entity_type>: config } }`, where a config accepts
`title_property` (an existing property whose value replaces the entity name;
omit it to keep the name), `fields` (ordered property keys to show; omit it for
Lodge's curated facts, and pass `[]` only when the card should show no
properties at all), `image` (`true` for the
entity's picture — its avatar, resolved from upload, agent, or
`avatar_property` — or `{ property }` naming an image-URL property), `stats` (`false` hides the counts row), and `links`
(`[{ label, href?, action? }]`). `href` templates substitute `{id}` and
`{property_key}` and open in a new tab; a link with `action` invokes the
pane's `onCardLink(action, entityId)` callback so the app can route to one of
its own pages.

For a dedicated map, import the built-in geographic view directly.

```tsx
import { Map } from "@lodge/maps";

export function OperationsMap() {
  return (
    <Map
      basemap="carbon"
      mode="clusters"
      filters={{ layer: "operational" }}
      settings={{ geo_place_labels: "quiet" }}
      style={{ height: "100%" }}
    />
  );
}
```

Choose `canvas`, `carbon`, or `atlas`. The styles reuse the deployment's audited
vector sources and fonts. Deployments without compatible vector layers keep
their configured style. Camera, filters, controls, cards, commands and selection
events use the same options as the network pane, with the view locked to geography.
Open **Map tools** to search or change display settings. Set `controls={false}`
for a canvas controlled entirely by the app. Existing geographic network embeds
use the same floating tools. The standalone React package has a separate API for
drawing local geometry outside Lodge.

Initial pane settings can be placed directly beside the source fields in
`graphs[0]` or in `pane_states[0]`. If both contain the same setting,
`pane_states[0]` wins. Geographic settings include `geo_map_mode` (`points`,
`clusters`, or `heat`), `geo_show_labels`, `geo_show_relationships`,
`geo_show_imagery`, `geo_camera`, `geo_temporal`, `geo_timeline_collapsed`,
`geo_space_time_search`, `drawn_zones`, and `geo_annotations`. These settings
are applied before the first map render; a locked map does not need an
imperative mount-time command.

The source kind is `ontology` for both relational and geographic ontology
views. Select the map with `graphs: [{ kind: "ontology", view:
"geographic" }]`. Do not use `kind: "geographic"`, wrap the entry in
`{ source: ... }`, or put `view_mode` in `graphs`; `view_mode` is the imperative
command field for changing an already-mounted, unlocked pane. Configure a
locked map through `initialView` and do not send a second mount-time command.

```tsx
import { useRef } from "react";
import { EmbeddedNetworkPane } from "@lodge/network";

export function TeamMap() {
  const network = useRef(null);
  return (
    <section className="h-[36rem] min-h-0">
      <button
        onClick={() =>
          network.current?.command({
            entity_types: ["team", "coach"],
          })
        }
      >
        Coaching view
      </button>
      <EmbeddedNetworkPane
        ref={network}
        className="h-full min-h-0"
        controls={{ all: false, status: true, search: true }}
        initialView={{
          graphs: [{
            kind: "ontology",
            view: "geographic",
            geo_map_mode: "clusters",
            geo_show_labels: false,
            geo_camera: {
              longitude: -89.5,
              latitude: 43.5,
              zoom: 6,
              pitch: 0,
              bearing: 0,
            },
          }],
        }}
      />
    </section>
  );
}
```

`EmbeddedNetworkWorkspace` remains an alias for existing app source, but it now
uses the same single-pane behavior. The frame must have non-zero width and
height. App code receives no reference to the parent DOM, authenticated client,
private data bridge, or network renderer internals.

Use `listOperationalObjects` for queues, directories, and profile workbenches.
Each page is joined on the server and includes lifecycle state, open and pending
operation counts, the latest operation, and bounded linked world entities with
avatar URLs. Follow `nextOffset` until `hasMore` is false. Do not call
`getEntity`, `getEntityOperations`, or `getEntityAvatar` once per row to rebuild
that projection in the browser.

The ontology read methods are the published `@lodge/sdk` package's own
`ontology` module, inlined into the preview. `listEntities`, `countEntities`,
`getEntities`, `resolveEntities`, `resolveIdentifiers`, `searchEntities`, `listRelationships`,
`listEntityRelationships`, `getEntitiesRelationships`, `traverseRelationships`,
`listOperationalObjects`, `getEntity`,
`getEntityFacets`, `listPropertyValues`, `listEntityTimeSeries`,
`getEntityTimeSeries`, `getEntityTimeSeriesSnapshot`,
`getEntitiesTimeSeriesSnapshot`, `getEntityLifecycle`,
`getEntityDocumentCitations`, and `getEntityComputedValues` take the same options
and return the same shapes as `createClient(...).ontology(projectId)` outside
Lodge. An app leaves the workspace by replacing its named imports with that
object; no data call changes. The preview transport is the host bridge, which
admits only these read routes, fixes the project scope, and substitutes the
workspace's project for the `current` sentinel the module sends, so app code
never holds a project id or a credential.

`listEntities` is a server-ordered, server-projected page. `orderBy` sorts on
a canonical property (`"production_composite:desc"`) or on `mention_count`,
`name`, `updated_at`, `created_at`; `fields` returns only the named properties
and raises the requested page cap from 200 to 10,000 rows. The response reports
`requestedLimit` and the projected-property-cell-budgeted `effectiveLimit`;
`includeTotal` returns the
match count; `nextCursor` continues a page in constant time no matter how deep
it is. Ask for the ranked slice the screen needs instead of paging an entity
type into browser state and sorting there. `countEntities` answers a size
question without rows. `view: "summary"` is the directory and picker path: it
returns identity, type, mention count, and the batch-hydrated `avatar_url`
while omitting profiles, merged aggregates, properties, aliases, sources, and
context. Directory apps should render `avatar_url` directly instead of calling
`getEntityAvatar` for each row.

The app frame has no network of its own, so the SDK reads a record's picture over
the app's data channel when an `<img src>` names an `avatar_url`, as the person
viewing the app and only once the picture nears the screen. The `error` event
fires when the record has no picture. Pictures on other sites stay blocked, and
the preview's console says so: set the entity type's `avatar_property` instead.

Summary pages and projected directory reads use the compact directory read path:
the governed visibility query's identity/projection columns are carried directly
into the response, so the server does not hydrate full entity rows just to
render a picker. An exact
`includeTotal` remains available; it is evaluated as a separate bounded count
under the same project, branch, tenant, policy, subject-scope, and marking
predicates instead of a `count(*) OVER()` attached to every page row. Omit
`includeTotal` for the fastest autocomplete path and follow `nextCursor` or
`hasMore` for completeness.

For a page of records with a few links each, pass `relationshipLimit: 2`
(0–10; omitted by default). Each item includes canonical `relationships`
and `relationships_window` with `returned`, `total`, and `has_more`.
Links are batch-read under the same project, branch, and access rules.
Follow the ordinary relationship endpoint when `has_more` is true; a bounded
window is not a complete relationship set. This avoids a second request per
record when displaying projected totals beside their linked people or teams.

`resolveEntities(entityIds, { fields?, view?, includeAll? })` makes the same
batched read and also returns `refs`, one entry per requested id, so an id is
never silently dropped: `status` is `live`, `redirect` (the entity was merged;
`entityId` is the survivor, whose record is in `items`), `tombstone` (deleted,
with `reason`, `successorId` and `deletedAt`) or `not_found`. Use it when the app
holds saved ids. `getEntities` returns the records only.

`getEntities`, `getEntitiesRelationships`, and `getEntitiesTimeSeriesSnapshot`
answer for many entities in one round trip with batched server reads: rows by id
in request order, the first relationship window of each entity, and every
timeline value of each entity at one instant. Use them for rosters,
comparison views, and season tables instead of one call per row; hidden
entities are omitted, never reported.

`traverseRelationships` walks a neighbourhood (a coaching lineage, an org chart,
a supply chain) transitively in one request: pass the start entities and an
allowlist of relationship types, and the server expands one depth at a time
under the same access rules, returning each relationship once with the depth
that found it. Use it instead of one `getEntitiesRelationships` call per hop;
when `truncated` is true, `truncatedReason` says whether `maxEdges` or
`maxDepth` stopped the walk. See [Relationship traversal](api/relationship-traversal.md).

When a season spans dates rather than one instant, pass `validFrom` and
`validTo` together to the single or batch relationship read. The result
contains every canonical relationship whose validity overlaps that closed
range. Do not combine the range with `validAt`.

`getEntitiesTimeSeriesSnapshot(..., { includeHistory: true, propertyNames })`
returns complete bounded histories for 1-32 named properties. The ontology
reader groups compatible source references into shared cached scans; app code
must not reach through to backing DataTables or temporary derived tables to
reconstruct history. A request exceeding the explicit history capacity fails
instead of returning a silently partial season.

For cohort analytics that only need bounded aggregates, pass a
`historySummary` and `includeSnapshot: false`. Lodge reads the governed packed
series through a revision-keyed shared projection, omits unused scalar values,
and invalidates cached summaries when the normalized publication, source table
transaction, or active entity-resolution revision changes.

Use `queryEntitiesTimeSeriesSummary` when the app needs to discover that cohort
as well as aggregate it. The request selects an entity type, static property
filters, bounded group filters, projected entity fields, and summary fields in
one governed call. Lodge reads only the active mapping version and rejects an
incomplete normalized publication instead of mixing superseded mapping history
into current values. This is the default for complete season and telemetry
screens; relationship fan-out is not a cohort-discovery mechanism. On large
cohorts use `historySummary.wireFormat: "compact"` and set `valueFields` to the
aggregate fields the app consumes so unused statistics never cross the bridge.
The SDK sends the densest wire for `"compact"` and restores the ordinary
`TimeSeriesSummary` objects before returning to app code.

For churn questions (who changed team, account or assignee between consecutive
periods, and how often entities of a kind move), pass
`historySummary.projection.transitions` instead of downloading every entity's
rows and comparing them in the browser. Lodge returns the moves, per-pair
outcome totals and binned counts from the materialized cohort under the same
governance, and pages the rows with `nextCursor`. See
[Entity time series: Transitions](api/entity-timeseries.md#transitions) for the
request and the tie-breaking rules.

Use `searchEntities` for explorer search. It searches the complete visible
ontology through the indexed name and alias surface and returns `total`,
`hasMore`, and `nextOffset`. A 200-row SDK limit is a transport page size, not
an ontology boundary. Do not fetch one page and present it as complete, and do
not download the entire ontology into browser state merely to search it.

Use `listEntityRelationships` for profiles and timelines. It confines reads to
the selected entity, accepts `relationshipType` and `validAt`, and remains
complete through pagination. It also accepts `validFrom` plus `validTo` for an
overlapping date range. Use `getEntityTimeSeriesSnapshot` for season views
that need all temporal properties at one instant without per-property fan-out.

Within one preview, identical JSON reads are coalesced and reused for up to 10
seconds, bounded to 64 entries and 16 MiB. SDK mutations clear that cache after
success. Call `refreshData()` before reloading when another client may have
changed the project and an immediate fresh read is required. Binary reads and
arbitrary external fetches are never cached by this layer.

A read is delivered whatever its size. Results up to 5 MiB cross to the preview
as live objects; past that the host encodes the JSON once and transfers the
buffer, which the frame parses back into the same value, so a full page of rich
rows arrives without the app doing anything differently. The transport refuses
only beyond 32 MiB, the same ceiling binary reads have always had. For the
ontology reads that sits far above the route's own page cap, which stays the
real bound; for `call`, whose capability results have no row cap, it is the
bound.

`getEntityAvatar(entityId)` returns a preview-local blob URL when the entity
has a stored avatar and `null` otherwise. Load avatars for visible rows or an
open profile rather than fetching an entire directory at once, and call
`URL.revokeObjectURL(url)` when the component stops rendering the image.

Durable writes follow a governed Ontology Action model:

- list the project's governed operation types;
- read the actions and action-run history available for one entity; and
- apply an operation by stable name or ID to a target entity.

The app agent can inspect this contract directly with
`query_app_workspace(action="read_sdk_reference")`. It must use the returned
method signatures and option names before editing SDK calls instead of deriving
frontend options from backend JSON fields or runtime error text.

For a shared agent capability, call `describe(name)` when the app needs to
inspect its complete schema, then pass that schema's exact argument names to
`call(name, arguments)`. These names intentionally match the agent capability,
including snake_case options:

```tsx
import { call, describe } from "@lodge/sdk";

const schema = await describe("query_ontology");
const result = await call("query_ontology", {
  entity_type: "athlete",
  property_filters: ["position:eq:guard"],
  limit: 20,
});
```

`query_spreadsheet_workspace` reads saved project workbooks under the viewer's
asset permissions. Discover workbooks with `list` pages of up to 20; follow
`next_cursor` while `has_more` is true, even if a page is empty. Use
`list_sheets` for each sheet's
`usedRowCount` and `usedColumnCount` (the bounding rectangle of saved cells,
including formatting), rather than the much larger editable grid dimensions.
Read that rectangle in bounded `read_range` calls, passing the returned
`revision` as `expected_revision` to each call. Compare the final `read` revision
with the original and restart if the workbook changed. Check each returned
`error` before interpreting data. A range exceeding 100,000 cells or the
Excel-compatible grid is rejected with HTTP 422; request smaller ranges instead.
For `read_formulas` and `read_styles`, pass `page_size` (1–10,000) in the
action's `input`. Follow each `next_offset` by passing it as `input.offset`
and pass the first response's `revision` as `expected_revision`. An unpaged
request with more than 10,000 matching cells is refused with HTTP 422; it does
not return an incomplete list.
`read_state` is a labeled, 200-row preview,
not a complete export. A server-backed workbook is a descriptor
of a larger table, so workbook data queries return an error directing the app to
the source table. Database statements for these calls have a 15-second limit,
with a 30-second cumulative database budget; transactions idle for 10 seconds
are closed by PostgreSQL. Each read also has a 30-second process deadline;
cancellation terminates its database sessions. Lodge admits up to two concurrent
spreadsheet or interactive SQL readers per project, four per tenant and four
across the installation, with at most one reader per API replica. If capacity or
Redis admission is unavailable, the call fails and can be retried. Requests are
limited to 2 MiB and responses to 16 MiB; an app receives HTTP 422 when either
byte limit is exceeded. Refresh the data explicitly when the user needs a new read.

`applyOperation` never accepts a project ID, caller identity, approval result,
or provenance claim from app code. The parent fixes project scope and Lodge
records the signed-in user. The operation service validates the target,
parameters, object state, role, and policy. Auto-executable operations run
immediately; operations that require approval return their pending run and must
continue through Lodge's normal approval surface. Every running App Workspace
keeps an **Approvals** control over the preview. Creating a pending run opens
that review dialog immediately, where the signed-in operator can inspect and
edit the declared fields, approve and execute, request revision when supported,
or reject without leaving the app. The control remains available afterward for
the project's other pending requests.

Only one open run of an operation may target the same object unless that
operation explicitly allows parallel runs. A duplicate proposal rejects with a
structured error whose `code` is `operation_run_already_open` and whose
`details.existingRun` contains the current run's `id` and `status`. This is an
expected workflow state and does not mark the preview as broken. Read the run's
`editable_fields` through `getEntityOperations`, then use
`updateOperationRunParameters` or `updateOperationRunTargetProperties` to save
allowed changes directly onto that pending approval. These methods remain fixed
to the app's captured project and pass through the same role, schema, readonly,
branch, and operation-policy checks as the native review surface.

```tsx
import { applyOperation, getEntity, listOperationTypes } from "@lodge/sdk";

const actions = await listOperationTypes({ targetEntityType: "athlete_ranking" });
const result = await applyOperation("set_athlete_rank", {
  targetEntityId: rankingObjectId,
  parameters: { rank: 4 },
});
const refreshed = result.status === "succeeded"
  ? await getEntity(rankingObjectId)
  : null; // the host opens its approval dialog for a pending action
```

### In-app approvals

An app can present the decision itself, as one compact card per case, instead
of Lodge's dialog. Pass `approval: "app"` to `applyOperation` or
`applyOperationById`; the host then does not open its dialog for that run,
including when the call is refused as a duplicate. Without the option the
dialog opens as before.

| Function | Does |
| --- | --- |
| `listOperationRuns({ status?, targetEntityId?, limit? })` | Runs in the project, newest first. `status: ["pending_approval", "pending_output_review"]` lists the open cases. |
| `approveOperationRun(runId, { execute = true, expectedVersion? })` | Approves, then executes unless `execute` is false. Returns the final run. `expectedVersion` is the run's `review_version` as the viewer read it; a changed run answers `409`. |
| `rejectOperationRun(runId)` | Cancels the run. |
| `requestOperationRunRevision(runId)` | Sends the target back, when the run's `review_decisions` include `request_revision`. |
| `getOperationRunEvents(runId)` | The run's audit trail, oldest first. |

A good decision card shows the target (`target_entity_name`), the action
(`operation_display_name`), the proposed values labelled from
`parameter_schema`, why it is proposed and the evidence (`source_refs`, or the
`rationale` on the run's `created` event when an agent proposed it), then
Approve and Reject. Disable the buttons while a decision is in flight and
reload the list afterwards. Hide them when the run's `can_approve` is `false`:
the operation type limits who may decide (`approver_roles`) or bars the proposer
from approving their own run (`allow_self_approval: false`), and the server
would answer `403`.

A run in `pending_output_review` belongs to an agent-task operation whose type
reviews agent output: its `parameters` hold what the agent reported, and nothing
has been written yet. App code cannot decide or edit it. Approve, reject,
request revision, and parameter or target-property edits of such a run from an
app answer `403`, because a person reviews an agent's output in Lodge's
approvals. Show it as waiting for review. In run history, name who decided with
`approved_by_display_name` (the approval to run) and
`output_reviewed_by_display_name` (the approval or rejection of the agent's
output).

```tsx
import { applyOperation, approveOperationRun, rejectOperationRun } from "@lodge/sdk";

const run = await applyOperation("assign_berth", {
  targetEntityId: vesselId,
  parameters: { berth: 4 },
  approval: "app",
});
// Render run as a card; on click:
await approveOperationRun(run.id); // or rejectOperationRun(run.id)
```

Decisions run as the signed-in viewer, with the same capability,
required-role, and subject checks as Lodge's Approvals view: an app never
grants a permission the viewer lacks, and a refused decision returns `403`.
The host adds the workspace ID to the decision's audit event
(`payload.app_workspace_id`) so reviewers can see which app it came from; that
is attribution only. Approval and revision are not part of the public API-key
contract, so these two functions are refused outside a signed-in session.

The iframe has an opaque origin, so `localStorage`, IndexedDB, cookies, and
similar browser persistence are unavailable. This is intentional. React state
is appropriate for transient UI details such as an open panel or an unsaved
filter. Shared or durable business state belongs in operational ontology
objects and changes through operation types.

World objects represent source-of-truth semantic facts. When an app needs to
attach workflow state to a world object, model a linked operational companion
instead of turning UI state into a world property. For example, an athlete
ranking app can link each world `athlete` to an operational `athlete_ranking`
object. `set_athlete_rank` or `vote_on_athlete` actions target the operational
object, preserving permissions, audit history, approval policy, branches,
lineage, and concurrency behavior. If the target object type is already
operational, the action may update its declared property directly.

The parent fixes the project ID for every request; app code cannot supply or
override it. Requests use the signed-in user's existing Lodge session and pass
the normal project-role, tenant, branch, operation-policy, export-control, and
disclosure gates.
Entity lists return bounded envelopes with exact `hasMore` and `nextOffset`
values, so an app can continue until it has read the complete matching result.
Every SDK read is pinned to the project captured by the preview host. IDs for
assets the same user can access in another project still return not found.

Apps may call `publishContext` with bounded entity/relationship selections, one
active asset, and a time range. Lodge exposes that structural state to the
workspace agent so it can follow what the operator is inspecting. Arbitrary
text is rejected, and published context is transient rather than durable app
state.

The agent can read and update the same source files, directory manifest, and
dependency manifest through the app-workspace capability. It has filesystem
tree listing, paginated regular-expression search with execution timeouts,
chunked file reads, and atomic `*** Begin Patch` diff hunks in addition
to complete file upserts and subtree deletion. Writes require the expected
revision, so an agent or browser cannot silently overwrite a newer saved edit.
Unsaved browser edits are never discarded by an agent-triggered reload.

## A panel beside the map

A map answers "where"; the panel beside it answers "how much, and when". To
build one, read what the map is showing through `onStateChange` and chart
that. The callback fires only when the answer changes, so an idle map costs
nothing, and it reports:

| Field | Meaning |
| --- | --- |
| `selectedEntityId` | the entity the operator selected, or `null` |
| `nodeCount`, `edgeCount` | what the pane holds after its filters |
| `totalEntities` | the project's entity count, when the pane knows it |
| `hiddenNodeCount` | what the filters and the replay clock are hiding |
| `loading` | true while the pane is fetching, so a chart does not read a half graph as a fall |
| `temporal` | `{ startEpochSeconds, endEpochSeconds, playheadEpochSeconds, rate }`, or `null` in "All time" |
| `entityTypes`, `centerEntityIds` | the filter the pane is under |
| `mapMode`, `regionLevel` | which map mode is drawn |

`temporal` is `null` rather than zero when the pane is showing all time: there
is no instant to plot, and an instant of zero is 1970 on every chart that
reads it. `centerEntityIds` is capped at 50; past that the pane is telling you
what it is centred on, not handing you its contents.

Combine it with the reads in `@lodge/sdk`: `selectedEntityId` says which
entity to chart, and `playheadEpochSeconds` says as of when, which is exactly
the pair `getEntityTimeSeries` takes.

```tsx
import { useRef, useState } from "react";
import { EmbeddedNetworkPane } from "@lodge/network";

export function SituationPanel() {
  const network = useRef(null);
  const [state, setState] = useState(null);
  return (
    <section className="flex h-[36rem] min-h-0 gap-3">
      <EmbeddedNetworkPane
        ref={network}
        className="h-full min-h-0 flex-1"
        onStateChange={setState}
        initialView={{ graphs: [{ kind: "ontology", view: "geographic" }] }}
      />
      <aside className="w-72 shrink-0 space-y-2 overflow-y-auto">
        <p>{state?.nodeCount ?? 0} on the map</p>
        <p>{state?.hiddenNodeCount ?? 0} hidden by the clock and filters</p>
        {state?.temporal ? (
          <p>
            as of{" "}
            {new Date(state.temporal.playheadEpochSeconds * 1000).toUTCString()}
          </p>
        ) : (
          <p>all time</p>
        )}
        {state?.selectedEntityId ? (
          <EntityChart
            entityId={state.selectedEntityId}
            asOf={state.temporal?.playheadEpochSeconds ?? null}
          />
        ) : (
          <p>Select something on the map.</p>
        )}
      </aside>
    </section>
  );
}
```

Charts themselves are the app's own: import a charting library the way the
app imports any other dependency, or draw SVG directly. Lodge supplies the
state and the reads, not the chart.

## Where a value came from

Tag each value the app shows with the Lodge data it was read from. A
right-click on a tagged value opens Lodge's menu over the app: **View source
row** opens the row the value was read from in a new tab (a table row, through
its `#locator` link), **Show lineage** shows the mapping that wrote it, the
table and its last update, and the connector or transform upstream of the
table, and **Why this value** shows the current value beside what each source
recorded and the records merged into the entity. Everything comes from the
value's stored provenance, so no app names its sources, and untagged elements
keep the browser's own menu.

```tsx
import {
  derivedAverage,
  listEntities,
  lodgeDerivedRef,
  lodgeRef,
  openValueMenu,
  valueRef,
} from "@lodge/sdk";

const athletes = (await listEntities({ entityType: "athlete" })).items;
const height = derivedAverage(athletes, "height_in");

<td {...lodgeRef(athlete, "height_in")}>{athlete.properties.height_in}</td>
<b {...lodgeDerivedRef(height)}>{height.value}</b>
```

- `lodgeRef(entity, property?)` and `lodgeRelationshipRef(relationship,
  property?)` return `data-lodge-*` attributes to spread on the element. Leave
  out the property to tag the record itself.
- `derivedCount(entities)`, `derivedSum(entities, property)`,
  `derivedAverage(entities, property)` and
  `derivedCompleteness(entities, properties)` compute a figure from a read and
  list every value it used; `derivedValue(value, from, how?)` does the same for
  any other figure. Pass the records the figure actually uses, already
  filtered, and name the filter: `derivedSum(openInvoices, "amount", { where:
  "status is open" })`. `lodgeDerivedRef(derived)` tags it.
- Right-clicking a derived figure breaks it down for the viewer. The menu says
  how it was computed ("Sum of Amount over 95 Invoice records where status is
  open"), or, for a figure that does not say, which properties of which records
  the app read. It groups the inputs by record type, status, linked record,
  category or month, with each group's count, amount and share, and lets the
  viewer drill into a group, search and order its records, open them as a
  table, and open any record's own menu. A figure tagged without `how` whose
  shown value is not the plain sum of its inputs says so. The grouping runs on
  the server as the viewer, so records the viewer may not read count only as
  hidden, and amounts they may not see stay out of every total. The element
  carries a short key and the inputs stay in the app, so a figure over
  thousands of records is fine (up to 100,000 inputs).
- Canvas maps and chart libraries draw marks with no element to tag. Call
  `openValueMenu(event, valueRef(entity, property))` from the mark's
  right-click with the pointer event: deck.gl's `info.srcEvent`, maplibre's
  `event.originalEvent`, or the chart's `onContextMenu` event. Nodes and map
  markers in `<EmbeddedNetworkPane>` already offer **Where this came from**.
- An app that handles a right-click itself (calls `preventDefault`) keeps it,
  and text fields keep their own menu.

The menu reads provenance as the person viewing the app, never as the app. In
the workspace preview that is the signed-in operator. A published app's
viewers see it through their own Lodge session; a viewer without one is asked
to sign in to Lodge, and the menu shows nothing from the project. The app frame
only names the values; it never receives what the menu reads. Profile values on
an entity's Lodge page carry the same tags and open the same menu.

## Navigating a multi-section app

An app with more than three top-level sections navigates from a left sidebar,
never a row of top tabs. `AppShell` from `@lodge/layout` is that frame: it fills
the app, draws the sidebar from the host's `--sidebar` tokens, collapses to an
icon rail with tooltips below 900 px (or `railBelow`), moves between sections
with the arrow keys, and makes the content beside it the only scroll area.

```tsx
import { AppShell } from "@lodge/layout";
import { Building2, LayoutDashboard, MessagesSquare, TriangleAlert } from "lucide-react";

<AppShell
  title="Discovery"
  icon={Building2}
  sections={[
    { id: "overview", label: "Overview", icon: LayoutDashboard },
    { id: "pains", label: "Pain points", icon: TriangleAlert, count: pains.length, group: "Findings" },
    { id: "interviews", label: "Interviews", icon: MessagesSquare, count: interviews.length, group: "Research" },
  ]}
  value={section}
  onChange={setSection}
  toolbar={<EvidenceFilter value={proof} onChange={setProof} />}
  banner={loadError && <LoadError error={loadError} onRetry={reload} />}
>
  {section === "overview" && <Overview />}
</AppShell>
```

The app keeps the open section in its own state. `heading` defaults to the open
section's label (`heading={false}` when every section draws its own title),
`toolbar` holds that section's filters and actions, `banner` holds load
progress and load errors, and `padded={false}` gives full-bleed content such as
a map. A section's `alert: true` shows its count in the destructive color, for
counts that need attention. The document never scrolls: to move the page, scroll
the `.lodge-shell__content` element. Tabs remain fine for a few sibling views
inside one section or a modal.

## Reviewing video

`VideoPane` from `@lodge/video` plays one project audio or video file inside an
app. It is built for review work: frame stepping, keyboard control, events as
markers on the scrubber, and overlays drawn from model output.

```tsx
import { VideoPane } from "@lodge/video";

<VideoPane
  videoId={game.videoId}
  fps={29.97}
  events={possessions.map((p) => ({ id: p.id, time: p.crossingSeconds, label: p.label }))}
  selectedEventId={selected?.id}
  seekTo={selected?.crossingSeconds}
  overlays={detections}
  onEventSelect={(event) => select(event.id)}
  onFrame={(state) => setPlayhead(state.time)}
/>;
```

- `fileId` plays any audio or video file; `videoId` plays a registered video's
  source file. Times are seconds on the video's own clock.
- `events` are `{ id, time, end?, label?, color? }`. Clicking a marker or
  pressing `[` / `]` seeks to it and calls `onEventSelect`.
- `overlays` are `{ time, end?, shapes }`, shown on the frame containing `time`
  (or every frame through `end`). Shape coordinates are 0..1 of the video
  frame, so they stay on the picture when the pane is letterboxed.
- Paused scrubbing finishes one decode at a time and keeps the newest requested
  position. The browser buffers media ahead; revisiting one of the last sixteen
  decoded paused frames can show a scaled preview immediately while the full
  frame settles. Preview memory is bounded to about 15 MiB per pane and is
  cleared on a source change, playback failure, or capability refresh.
- Paused scrubbing anywhere in the video also shows a storyboard tile, the
  nearest keyframe at or before the requested time, at once, while the exact
  frame decodes behind it; the exact frame replaces the tile when it lands for
  the newest position, and playback hides it. The pane reads the storyboard
  with `getVideoStoryboard` and `getVideoStoryboardSheet`. The first read asks
  the server to build it. While it builds (a few minutes for a long film) the
  pane polls every 15 seconds and scrubs as it did before. A coarse overview
  sheet loads first, then fine sheets outward from the playhead, two requests
  at a time. Storyboard memory per pane is the compressed sheets plus at most
  six decoded fine sheets and the overview, and is released when the file
  changes. A file with no storyboard scrubs exactly as before.
- The scrubber issues at most one seek per animation frame while dragged, and
  the time display follows the requested position immediately.
- `onFrame` reports `{ time, frame, fps, fpsSource, duration, paused, ... }` for
  every frame shown. A review app reads `time` when the reviewer confirms or
  corrects a moment and writes it back through a governed operation.
- Keyboard while the pane has focus: Space or K play/pause, Left/Right or `,` /
  `.` one frame, Shift+Left/Right one second, J/L five seconds, `[` / `]`
  previous/next event, Home/End.
- Pass `fps` when the frame rate is known. Otherwise the pane measures it from
  presented frames during playback and assumes 30 until then.

The pane never downloads the file. It asks the server for a playback URL
(`getMediaUrl`), a capability that grants that one audio or video file by byte
range and expires after an hour; the pane re-mints it ten minutes before
expiry and keeps the viewer's position. The app preview's CSP permits media
only from `/api/media/` on the Lodge origin and from blobs, so no other URL on
the origin plays as media. Published apps serve no project files, so the pane
is not available there.

## Real-user timing

Server timings say what the API spent. They cannot say what a person waited
for, which also includes the transfer through the host bridge, the JSON parse
inside the app frame, queueing in the host, and the first render. The
workspace host measures those for every app, with no change to app code, and
reports aggregates to the server.

### What is recorded

For each data request the app makes through the bridge (`api`, `apiBinary`,
`apiUpload`, `fetch`, and the capability calls):

- the route template, with path parameters replaced (`GET
  /ontology/entities/:id`, `GET /assets/:kind/:id/avatar`); a request the host
  refuses is counted as `RPC rejected`
- the HTTP status class: errors (4xx, 5xx, or no response), and throttled
  (429 and 503, which the SDK retries on its own)
- whether the host repeated the request (for example after refreshing an
  expired session)
- the server's own handler time, from the `Server-Timing: total;dur=` header
  the API sends on app data routes, when present
- the total wall time from the app's call until the result is delivered and
  parsed inside the app frame, which includes host queueing and any
  cache-served read
- decoded response bytes

For the app as a whole: time from the frame loading to the host starting the
app's code, time from the frame loading to the first non-empty DOM, the
number and total length of long tasks (engines that report them), and the
screens the app marks ready.

Latency is kept as fixed-bucket histograms (5 ms up to 40.96 s, doubling),
so reports from many visitors add exactly. Percentiles are therefore bucket
upper bounds, capped by the observed maximum.

### Marking a screen ready

```ts
import { markReady } from "@lodge/sdk";

markReady("Roster"); // once the Roster screen shows its data
```

The host records the time from the app starting to the call under that label.
The label is a fixed name (letters, digits, spaces, `_ . : / -`, at most 48
characters), never an id, a person's name, or any per-visitor value. A label
that contains an identifier is recorded as `unnamed`, and an app is limited to
24 distinct labels. Outside App Workspace (an external app, a test, a build)
`markReady` does nothing.

### Privacy

The report holds route templates, counters, byte totals, histograms and
screen labels, and the server rejects any key outside that schema. It cannot
carry a request body, a query value, an entity id, a user id, a token, or a
record of any single visitor or request, and the server stores no identifier
with it. Anyone running the app contributes to the same totals, including an
editor previewing it. `Server-Timing` exposes one duration, sent only on app
data routes and never on authentication routes.

### Where it goes

The host posts the slice recorded since its last report to
`POST /api/app-workspaces/{id}/timings` every minute, when the page is hidden,
and when the session ends. It is accepted from anyone who can run the app
(`app.read`). Diagnostics are posted once per run, before any visitor has
acted, so timings have their own cadence.

The server keeps a rolling 24 hours in one Redis hash per workspace and
branch, bucketed every five minutes, under a strict byte budget (768 KiB per
workspace, 12 KiB per bucket) with a TTL on the key. The Redis behind it is
shared with the job broker and never evicts, so any write that would pass a
bound, fail on contention, or hit a Redis error drops that sample and still
answers `202`. Timings are therefore a sample under pressure, never a source
of request failures.

### Reading a given app's timings

- `GET /api/app-workspaces/{id}/timings` returns 15 minute, 1 hour and 24
  hour summaries (per route: count, errors, throttled, retried, bytes, wall
  and server p50, p95 and max; per screen: count, p50, p95, max and the last
  20 durations; vitals) and a five-minute request series. It requires
  `app.write` (project editors), so a viewer, or a member of another
  project, cannot read it.
- `read_report(workspace_id)` in
  `backend/modules/app_workspaces/runtime_diagnostics.py` returns the latest
  diagnostics report with the same summaries (without the series) under
  `timings`, and `read_timings(workspace_id)` in
  `backend/modules/app_workspaces/runtime_timings.py` returns them on their
  own.

## Deployment contract

The backend image builds and includes the workspace compiler for MCP publication
builds. For host-native development, run
`node frontend/scripts/build-app-compiler.mjs` after installing frontend
dependencies and whenever the compiler, its bundled SDK, or Tailwind inputs
change. The generated compiler lives under `build/app-compiler`; the worker
requires Node and `frontend/node_modules/esbuild-wasm` locally.


The browser IDE runs on a dedicated sibling origin configured per deployment.
The gateway refuses to start without both the IDE origin and the exact Lodge
parent origin configured, the reverse proxy routes IDE hostnames only to the
IDE gateway, and frame policies pin the embedding relationship in both
directions: the Lodge page may frame only the configured IDE origin, and
gateway responses allow framing only from the configured Lodge parent.

A session opened on a verified tenant custom domain records that domain as its
own parent, and only when the domain belongs to the workspace's tenant. The
gateway then allows framing that session from the domain instead of the
configured parent; every other session keeps the configured parent, and a
malformed recorded value never widens the policy. On a custom domain the app
page frames the deployment's IDE origin (custom domains have no `ide.` name),
which nginx sets per host.

## Reading other projects from a published app

A published app reads the project it was published from. To show records from
other projects of the same organization, the publisher picks them as *source
projects* in the publish dialog (**Source projects**), or sends
`source_project_ids` when publishing, or `PUT
/api/app-workspaces/{id}/publication/sources`. The publisher can pick only
projects they can read. Each pick is a request that waits for the people who
manage that project's members: it appears under **Project members**, in
*Published apps that read this project*, with **Approve** and **Revoke**.

Until approved the app reads nothing from the source. After a revocation, when
the publisher loses read on the source, or once the publication is unpublished
or its app archived, it stops on the next request. Postgres applies the same
rule to every record read, so a handler that forgets to check cannot read a
source nobody approved.

In the app, `await sources()` returns the ids of the source projects the app
reads right now (pending and revoked sources are absent). `ontologyOf(sourceId)`
and `networkOf(sourceId)` give the same reads as `client.ontology(projectId)`
and `client.network(projectId)` of the published package, bound to that
project, including the type catalogue (`/projects/{source}/ontology/effective`)
and the packed graph. Without them a read is of the app's own project. The host
forwards the id as `project_id` for path, query and body shapes alike, and the
server answers `404` for a project the app does not read, exactly as for one
that does not exist. The preview reads the same sources so app code runs unchanged: `sources()` lists
the approved sources of the app's live publication that the previewing person
can also read, and their reads go to the ordinary signed-in routes on the
source's Main, which check that person's access again (embedded panes with GET
only). The preview refuses any other project, any write to a source, and every
project but its own before the app is published. External apps use
`lodge.sources()` and `lodge.ontologyOf(id)` from `createLodgeClient`, and
`sources`, `ontologyOf` and `networkOf` exist on `configureAppSdk` with an API
key (which has no sources, so `sources()` is empty). Native apps opened inside
Lodge read as the signed-in person, whose project access decides what they see.

## Distribution compatibility

The durable boundary is the versioned source workspace plus the finite SDK
contract. A published app is served from its immutable bundle at its hosted
link, and a verified tenant custom domain can open it directly from a path
(see [custom domains](admin-panel/custom-domains.md)); publishing it for the
organization lets members read it as themselves through Lodge sign-in on that
domain. Unpublished edits never reach it. A future managed build, approval or
deployment service can consume a specific saved revision without introducing a
second app record or migrating source out of workspaces. Such a service must
preserve the same project authorization and audit rules and should add
immutable dependency artifacts before claiming cryptographically reproducible
builds.


## Inspecting an app's data

Project admins can open **Data this app reads** in the app toolbar. The page
opens with a short explanation of its columns, then lists the record and link
types referenced by the app's code or recorded visitor reads. Each row shows
the type's own icon, color and description, the fields the app shows, how many
records exist (link types show the two record types they connect), the table
that loads them or **Created in Lodge** when no table does, and when a visitor
last viewed it. On a phone the side columns fold into the type's cell.

Select a type to see where its data comes from. A type with one source opens
its chain at once; with several, open one. The chain reads top to bottom: the
connections, sheets and files it **starts in** (connections show their brand
logo), the tables and transforms it **passes through**, the table it is loaded
into, the mapping that turns each row into a record or link, and the app. Each
step says in plain words what kind of step it is and, where it is not the next
step down, which step it feeds. Repeated source names at one step appear as a
counted disclosure that exposes every distinct source record. A type no table
loads explains that people, agents, apps or document reading create its
records. The dialog ends with every field the app shows and when a visitor last
viewed it.

The page requests `GET /api/app-workspaces/{id}/data?include_sources=false` to
load usage, with each type's `description`, `icon`, `color`, `record_count`
(visible records; `null` for link types) and `link_from` / `link_to`. It then
requests `?include_lineage=false` for every type's direct source tables, which
fill the **Comes from** column; if that fails the rows stay usable and point to
the dialog. Opening a type requests `?source_type={name}&include_lineage=false`
to load direct source tables and refresh metadata without walking upstream,
checking recursive freshness or gathering project-wide alerts. Opening a source
requests `?source_type={name}&source_mapping_id={id}` to trace only that readable
mapping. Each upstream origin carries `depth`, `feeds` (the ids of the steps or
mapped table it feeds) and, for a connection, `connector_type`.
`lineage_included` distinguishes computed history and health from
omitted history: empty origins or alerts in direct mode do not establish that
there are no earlier sources or problems. The default endpoint still returns
the full report.

Every mode requires the same app, project-admin, ontology and export-policy
permissions and reads Main. Restricted sources remain counted without exposing
their names, and a selected mapping never changes that aggregate count.

A source's `table` is `null` when the viewer can't see the mapped table. When
the only reason is a record hold (the table's data just changed and Lodge is
re-checking who may see it), `table_access_updating` is `true` and the page
says the table's access is being re-checked instead of calling it a table the
viewer can't open. The table shows again once the access worker classifies it,
usually within a few minutes, and holds hide a table from every reader,
administrators included. Upstream steps work the same way: `withheld_origins` counts
the ones the viewer may not read, and `updating_origins` counts the ones hidden
only while their access is re-checked. Neither is ever named.

## Address search

In a project preview, use `searchAddresses(query)` from `@lodge/sdk` when an
operator submits an address or place. The managed provider returns up to five
results with a display label, latitude, and longitude. Ask the operator to
select a result before using its coordinates. Lodge checks project read access
and the project's IRB and export policies before submitting the lookup to Azure
Maps. Public app links do not expose this preview capability.

### Project Outbox

The signed-in Main preview can read the project email queue with
`getOutbox(before?)` and change it with `updateOutbox(command)`. The commands
are `queue`, `reschedule`, `cancel`, `schedule`, `pause`, and `send_test`. An operator
confirms one complete message before queueing it. A queued message may carry
`send_after`, a time with an offset at most a year ahead: it is not sent
before then, and `reschedule` moves or clears it while the message is still
queued. The queue is visible to project members
who can execute operations and changes require app write access. Project
administrators set the sending schedule and bind an existing Gmail connector.
Sending defaults to paused. A shared sending account must permit scheduled
use and grant Gmail send permission.

The worker claims one message per eligible project on a one-minute cadence.
The configured weekdays, time zone, window, and daily limit determine when
it may claim a message, oldest due first, where a message is due at its
`send_after` or, without one, when it was queued. A schedule may configure
one or more Gmail senders via `senders: [{ connector_id, daily_limit,
enabled?, warmup_enabled? }]`. Each sender paces its own daily cap (when
`warmup_enabled` is true, automatically ramping from 5/day by +5 every 4 local
days up to `daily_limit`). Unpinned cold messages distribute across ready
senders by lowest daily utilization. Passing `reply_to_message_id`,
`provider_thread_id`, or `follow_up: true` on `queue` pins the exact mailbox
that originally emailed that prospect and threads the message in Gmail via
`threadId`, `In-Reply-To`, and `References`. `next_send_at` in the
snapshot is the next slot for the earliest due message, or null when nothing
is queued or sending is paused. `project_id` in the snapshot names the queue's
project, so an app can send a person to
`/connections/gmail/connect/{project_id}` to connect Gmail for that project
without choosing it again. It reserves an attempt in the database before contacting
Gmail, then records that message's outcome. Interrupted or uncertain delivery
requires mailbox review before an operator queues another attempt. Pausing
prevents future claims. A message already in delivery can complete. Cancelling
a queued message preserves its history.

`send_test` sends one subject and body to the signed-in person's own email
now, with `[Test] ` before the subject. It skips the queue, the sending window
and the daily limit, and goes out through the chosen Gmail connector, else the
scheduled one, else the project's only one. The sender's own grant on that
account is required. A person may send 20 tests an hour per project. It answers
`409` with no Gmail account to use, `429` over the limit, and `503` when the
limit cannot be counted. The result carries `test_sent_to`.

Published app links do not expose the Outbox. There `getOutbox` and
`updateOutbox` reject with code `outbox_unavailable_in_public_app` and status
`403`, without a preview error, so an app can say that sending works inside
Lodge.
