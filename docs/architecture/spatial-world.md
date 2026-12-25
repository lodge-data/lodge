# Spatial world view

The Spatial view is the local-coordinate counterpart to Lodge's Relational and
Geographic ontology views. It renders a governed 3D model attached to a room,
facility, vehicle, or other ontology entity without treating local coordinates
as longitude and latitude.

## Getting room geometry into Lodge

The Spatial toolbar accepts a binary glTF (`.glb`) file for a room scan,
photogrammetry export, CAD export, or other self-contained local scene.

Choose the ontology entity that the model describes, then upload the source.
Lodge stores the immutable source as a file asset, validates and extracts its
renderable assets in the background, and publishes a versioned model only after
validation succeeds. A GLB is wrapped in a local 3D Tiles manifest internally;
the original GLB remains the governed source file.

Room geometry can therefore come from any capture or authoring tool that
exports GLB. Typical inputs are a phone LiDAR room scan, a photogrammetry mesh,
or a CAD/BIM model converted to GLB before upload. Lodge does not implement
mesh decoding, CAD tessellation, or physics. deck.gl and loaders.gl render the
validated glTF scene. The existing Geographic ingestion path continues to
accept 3D Tiles ZIPs for large georeferenced facilities.

## Coordinate separation

The three ontology projections have different coordinate semantics:

- Relational uses force-layout coordinates.
- Geographic uses WGS84 longitude, latitude, and elevation.
- Spatial uses the model's local Cartesian coordinates.

Local GLB models are never added to the geographic layer. Georeferenced 3D
Tiles models can still be activated on the map. The Spatial camera fits the
actual mesh bounds instead of assuming a building or room size.

All projections share one pane-owned world clock. Relational validity and
geographic replay read that controller today, and the Spatial pane receives the
same controller rather than creating its own. Each immutable site-model
revision records the timezone-aware world instant represented by its geometry,
separately from upload, validation, and activation time. Geometry within one
revision remains fixed. This observation time is the ordering key required to
select the correct revision for a facility during historical playback.

## Ontology objects and local placements

The facility GLB is itself the room or facility entity. Objects are not baked
anonymously into that GLB and their geometry is not stored in arbitrary entity
properties. Two governed projections keep identity separate from motion:

- `site_model_entity_geometries` binds one immutable box or validated GLB to an
  ontology entity for the lifetime of a site-model version. A different mesh
  requires a different site-model version rather than silently changing the
  historical scene.
- `spatial_frame_transforms` records a static or observed child-to-parent pose
  between ontology entity frames. Geometry is stored once; time-series sensor
  updates write transforms rather than duplicating mesh data.

Project branches inherit an immutable Main site-model revision as one complete
assembly: its geometry bindings and frame transforms remain readable with the
model. Editing reconstruction in a branch creates a new branch-owned revision;
it never exposes an empty shell or mutates the Main assembly in place.

Each observed transform is a source-addressed claim, not a mutable time bucket.
Two sensors may therefore disagree about one entity at the same instant without
either observation being overwritten. The claim retains its DataTable row
identity and projection lineage; replaying the same source row is idempotent,
including across concurrent projection workers, and attempting to rewrite that
source claim with different values fails.

Raw spatial evidence is retained separately from the resolved transform. A
sensor may report either one resolved entity or a bounded, complete candidate
set with likelihoods and a stable detection identity. Ambiguous evidence keeps
its full pose, observer, timestamp, confidence, candidate list, source locator,
and payload hash, but it does not create or update an entity transform. Exact
replay is idempotent; reusing a source claim with changed evidence fails closed.
This prevents uncertain perception from silently becoming canonical world
state while preserving everything a later ontology resolution needs.

Explored space is retained as a third evidence kind rather than being inferred
from known entity poses. Each measured sensor ray records its observer and
frame entities, metric origin and endpoint, observation time, confidence,
operation lineage, and whether the ray ended clear or occupied. The ledger is
append-only and source-addressed: exact task replay is idempotent, while a
changed replay of the same claim fails closed. A bounded cursor API replays the
complete time-ordered evidence without silently dropping later pages.

No ray means unknown. Lodge does not fill unobserved volume, extend a wall past
its measured boundary, or create an entity merely because an occupied endpoint
exists. Geometry reconstruction and identity resolution consume this evidence
through governed operations; their outputs remain separately attributable
claims. This preserves the distinction between what a sensor actually measured,
what a reconstruction inferred, and which ontology identity was ultimately
resolved.

For progressive exploration, Lodge can derive a deterministic occupancy field
for one explicit ontology frame and world-time window. Ray traversal marks only
cells the sensor crossed; an occupied terminal marks only its terminal cell.
Repeated and conflicting observations update a confidence-weighted occupancy
belief, with unresolved conflicts retained as uncertain observed cells rather
than erased or promoted to objects. Free cells bordering absent cells form the
exploration frontier. Each result names the projection algorithm and resolution
and hashes the complete ordered source-evidence set plus the derived result, so
the same evidence reproduces the same view and a later observation produces a
distinct comparison point. The synchronous read refuses evidence windows or
cell sets beyond its explicit bounds instead of returning a partial map.
The same projection retains an ordered path for each observer and source
operation, collapsing repeated rays from one stationary sensor pose without
joining different robots or runs into a fictional route. Spatial renders free,
occupied, uncertain, and frontier observations plus those measured paths at the
shared world-clock playhead. Scrubbing time therefore reveals only evidence
available by that instant; unknown space remains absent, and the overlays never
replace or intercept the ontology entities operators inspect and edit.
While Spatial is following live time, each newly committed coverage batch emits
a durable, content-free project and branch invalidation. The pane refetches the
coverage projection and replaces only its overlay, preserving loaded room and
entity geometry, camera state, and selection. Replay buffers those invalidations
until the operator returns to live time.

The Spatial view derives one current transform per entity at or before the
shared world clock. Claims from independent sources inside the site model's
bounded fusion window form one belief candidate set. Lodge keeps only the
newest claim from each source, chooses the most recent parent frame, and uses a
geometry-scaled tolerance to identify a corroborating cluster. Corroborating
sources produce a robust confidence-weighted pose after spatial outliers are
excluded. Two conflicting sources never create a fictional midpoint; the
higher-confidence claim drives the pose and the belief is marked conflicted.
Manual assertions at the newest observation time remain authoritative.

The optional `spatial_belief_policy` in the site-model manifest configures
`fusion_window_ms`, `absolute_tolerance_m`, `relative_tolerance`, and
`orientation_tolerance_degrees` within strict bounds. The defaults are 250
milliseconds, 0.05 metres, one entity geometry diagonal, and 30 degrees.
Position or orientation outliers are excluded by the same recorded decision.
This is ontology world-model policy rather than simulator configuration.
Rejected or superseded claims never participate. A correction is another
append-only manual claim, so reversing it does not delete the original
observation or prior decision. Static transforms have no observation time and
remain the fallback when no active observation exists.

Lodge composes each visible child through sensor, robot, fixture, or other
parent frames until it reaches the room/facility root. Cycles, disconnected
frames, non-finite coordinates, zero quaternions, excessive depth, and
cross-project, tenant, or branch frames are rejected. Confidence on a resolved
pose is the weakest confidence along its frame path.

The renderer draws each box or GLB as the entity geometry itself; it does not
put graph dots over an anonymous scene. Selecting the room shell, sofa, sensor,
robot, or other geometry opens the same governed entity inspector used by
Relational and Geographic, so identity, properties, relationships, evidence,
and actions remain attached to the ontology entity rather than copied into the
renderer. The placement response includes the resolved frame path for audit,
but only when every entity in that path passes the caller's entity policy.

A validated GLB may also bind exact, source-derived scene-node paths to existing
ontology part entities. The mapping is one-to-one, branch-scoped, immutable for
the site-model version, policy-filtered on reads, and retained with projection
lineage. Spatial applies the mapping before identity inheritance, so selecting a
camera, battery, wheel, or other authored subassembly opens that part's normal
entity inspector and graph relationships. Lodge rejects missing or ambiguous
paths instead of matching names heuristically. A node binding proves visual
identity and assembly membership only: it does not invent a metric part pose,
collision solid, material property, load path, or physics result. Those require
their own governed geometry, relationships, constraints, and evidence.

Entity geometry also declares whether it participates in the source-model
overlay. `overlay_and_reconstruction` is the default for independently visible
objects. `reconstruction_only` is for semantic CAD subparts whose surfaces are
already present in the source model: the renderer hides those duplicate meshes
in Overlay and exposes them in Reconstruction for part-level selection and
inspection. The mode is immutable within a site-model version and is frozen in
spatial snapshots with the geometry binding.

For a selected entity, the inspector loads the complete active spatial belief
separately from the lightweight scene payload. It shows every competing pose,
its source identity, confidence, residual, inclusion decision, and physical
constraint result without truncating the candidate set. The read is derived
from the same transforms, relationships, geometry, and shared world time used
by snapshot capture; it creates no alternate state. Every candidate frame path,
observer entity, constraint reference, and constraint relationship must pass
current policy or the entire belief read fails closed.

Sensor feeds may create dynamic placements only when the adapter supplies all
of the following:

- `spatial_frame_entity_id`: the room or facility ontology entity whose ready
  site model defines the coordinate frame;
- `position_m`: a calibrated `[x, y, z]` metric position for each detected
  object;
- `sensor_position_m`: the sensor's own calibrated `[x, y, z]` metric position,
  when known.

`spatial_frame_entity_id` may identify the room root or a calibrated sensor or
robot frame already connected to it. This lets an adapter report an object's
sensor-relative position while Lodge resolves the room-relative result at read
time. Raw camera pixels (`x`, `y`) and normalized frame coordinates (`nx`,
`ny`) remain time-series observation evidence. Lodge never treats them as room
coordinates. An uncalibrated observation therefore remains queryable evidence
but does not appear at an invented position in Spatial.

## Immutable world snapshots

A simulation or replay run does not read a moving collection of live rows while
it executes. Lodge first captures a `spatial_world_snapshot` for one ready
site-model version. The content-hashed, append-only payload freezes its tenant,
project, branch, capture actor and source operation together with the model
source hash and manifest, normal ontology entity identities and complete
properties, lifecycle states, entity geometry bindings, local and root-resolved
poses, frame paths, projection lineage, and valid relationships among the
included frames at the capture instant.

Snapshot schema version 9 freezes CAD-node part identity and the source-derived
local and root-resolved metric frame of every newly bound node. Lodge extracts
that frame from the immutable GLB hierarchy in the same Z-up metric basis used
by Spatial; singular, reflected, or sheared node transforms cannot become part
frames. Historical bindings created before metric node frames were persisted
remain explicit with `metric_pose_available: false` and are never backfilled
from assumptions. The snapshot also records the site-model geometry
observation time, derived belief decision, selected transform's source locator,
and claim fingerprint. For every fused or conflicted pose it records the
method, policy tolerance, source claim IDs and locators, inclusion decisions,
residuals, and aggregate quality. A task can therefore reproduce which
evidence drove its starting world without mutating or discarding the competing
raw claims.

Normal ontology relationships may also declare a typed `spatial_constraint`
property with schema `lodge.spatial-constraint.v1`. The relationship name stays
project-defined; the property declares whether the source entity must be
supported by, contained by, separated from, or in face contact with the target
entity. A contact names the source and target faces (`x-`, `x+`, `y-`, `y+`,
`z-`, or `z+`) and may require angular alignment and a minimum tangential
overlap. This represents fixtures and side mounts without treating visual
proximity as attachment. Snapshot
capture evaluates declared box geometry and source-derived GLB envelopes as
oriented boxes in the resolved metric frame, then freezes the status, tolerance,
measured gap, alignment, overlap or overflow, and geometry basis. GLB envelopes are deterministic
local bounds measured from the immutable source vertices after the same glTF
Y-up to Lodge Z-up conversion used by the renderer; their local-center offset is
preserved rather than assuming the CAD origin is its center. They are explicit
conservative visual envelopes, not an invented high-fidelity collision mesh. A
violation is evidence, not permission to move an entity: capture preserves the
selected pose and the original relationship. Geometry without valid metric
bounds remains `unevaluated` with an explicit reason rather than receiving a
guessed envelope.

When a derived belief contains multiple source-addressed pose candidates,
snapshot capture evaluates every candidate against the same frozen
relationships and geometry. Each evidence row retains its aggregate status and
complete constraint measurements, including candidates rejected by belief
fusion. These audits are comparisons, not corrections: they do not alter the
selected belief, append-only transform claims, or any candidate pose.

A normal worker-backed ontology operation can govern the decision to prefer one
of those candidates. Configure a `resource_task` with the
`spatial_candidate_selection` driver, a `site_model_id`, one declared
`subject_role`, and an operation parameter containing the candidate transform
ID. The default policy permits only candidates whose frozen aggregate status is
`satisfied`; ontology configuration may explicitly permit `violated` or
`unevaluated` candidates when a reviewed workflow requires that behavior.

Selection captures and verifies an immutable input snapshot before evaluating
the request. The operation result and projection run retain the complete set of
alternatives, the chosen claim fingerprint, its constraint measurements, the
configured status policy, the actor, and the input snapshot ID and hash. A
successful decision appends a source-addressed `manual_asserted` transform and
then captures a verified output snapshot in which that exact transform is the
current belief. It never updates or deletes a sensor claim. A disallowed,
missing, malformed, or cross-scope candidate fails the operation transaction,
leaving no asserted transform or partial input/output snapshot behind.

In the live Spatial inspector, **Choose** on a competing pose opens that same
governed operation with the exact candidate transform fixed in the proposal.
The UI does not write a pose directly and does not substitute another operation
when `spatial_candidate_selection` is unavailable. Replay remains read-only.

The site model is the geometry source for the room or facility entity. Other
geometry remains bound directly to its normal entity. A snapshot does not add a
model-definition entity or an `instance_of_model` relationship. It records file
and geometry identifiers plus their immutable content hashes so a runner can
resolve the governed bytes without copying CAD or mesh payloads into arbitrary
entity properties.

Verification rejects both payload tampering and any mismatch between the hashed
payload and the row's scope, model, capture metadata, or record counts.
Snapshot capture fails when bound geometry is disconnected, a frame entity is
missing or archived, the model source lacks a content hash, or a supplied
operation run crosses project, tenant, or branch scope. The stored SHA-256 can
be recomputed before a simulator accepts the payload. Live ontology changes
after capture do not mutate an existing snapshot; a new proposed future starts
from a new snapshot.

### Decision snapshot property projections

A function-backed ontology operation may bound an immutable graph input without
discarding its entities or dependency topology. Its `graph_snapshot`
configuration accepts `entity_property_fields` keyed by entity type and
`relationship_property_fields` keyed by relationship type. Each value is the
exact property allowlist to retain. A `*` selector supplies the fallback for
unlisted types; when it is omitted, unlisted types retain all properties for
backward compatibility. An empty list retains identity and topology while
omitting properties. An optional `root_entity_property_fields` map uses the
same selectors and overrides the entity allowlist only for the operation target.
This lets validators retain full target details while reading only the required
comparison fields from neighboring records. Omitting it preserves the ordinary
entity projection for the target too.

The projection is recorded in the snapshot traversal contract and therefore in
the snapshot hash. Authorization still evaluates the complete entities and
relationships before projection: a field allowlist cannot conceal a denied
entity or bypass a property policy. Use projections to make the evaluator's
declared inputs explicit and keep stored decision inputs small, not to
silently truncate data after evaluation.

A graph input can also declare `entity_property_matches_root`, a map from entity
type (or `*` fallback) to scalar property names. A matching type is included only
when all named projected values equal the root's values. Types without a selector
remain included, as does the root; only relationships between included entities
remain. For example, `{"measurement": ["batch"]}` limits comparison measurements
to the target's batch. Missing projected fields fail the input, rather than
silently dropping records. Null matches null; booleans do not match numbers.

Selection runs after the entire bounded traversal is admitted and temporal
values are overlaid. It cannot conceal an unreadable neighbor, bypass a traversal
limit, or release source locks early. The selector is stored in the immutable
traversal contract and hash. Temporal source evidence remains retained, including
sources consulted to evaluate selection. Use a selector only when it defines the
validator's intended input scope; do not use it to hide an unresolved dependency.

### Decision input snapshot storage

For decisions over live measurements, add `timeseries_property_fields` to the
`graph_snapshot` configuration, keyed by entity type (or `*`) with explicit
property-name lists. These selected timelines are resolved together at execution
time and overlaid on the graph's scalar properties. Unlisted types receive no
temporal overlay; an empty list selects no timelines. A missing observation is
`null`, so an old scalar shadow cannot masquerade as current telemetry.

Each affected entity also carries `timeseries_snapshot` with the common `as_of`
instant and the complete selected observation values, timestamps, and source
counts. These bytes participate in the stored input hash. Temporal values pass
the same property-policy and marking checks as snapshot APIs; a denied value
refuses the decision instead of producing a partially redacted evaluation.
The project function remains responsible for its domain's freshness limits and
for distinguishing missing measurements from a measured zero.

Each function-backed run stores the exact graph its function evaluated in
`ontology_operation_input_snapshots`, one row per run, in the run's tenant,
project, and branch. The row holds the canonical JSON bytes (sorted keys, no
whitespace) that the run's `graph_snapshot_sha256` was computed over, so
verification hashes the stored value directly. The run result keeps only the
digest and `graph_snapshot_index`, which holds the schema version, root entity
ID, the entity and relationship IDs, and the traversal contract.

The snapshot is stored before the function runs, inside the run's execution
savepoint, so a run that fails afterwards leaves no snapshot behind. The
256,000-byte run result bound applies to the function's output and the index,
not to the snapshot. At the traversal caps of 1,000 entities and 4,000
relationships the index alone is about 200 KB, so a function that reads a graph
near those caps must return a compact result. The stored snapshot has its own
bound of 16 MiB of canonical JSON. A larger snapshot fails the run before the
function executes; it is never truncated. A stored snapshot cannot be updated
in the database except for its tenant and branch labels, which change when a
project moves tenant or a branch merge promotes the run.

`GET /api/ontology/operation-runs/{run_id}/input-snapshot` returns the stored
snapshot after hashing the stored bytes and checking them against the run's
recorded digest; a mismatch, a missing row, or a row stamped for another tenant
or project returns 409. The route requires `operation.run.read` and read access
to the run's target, and it applies the same graph visibility rule as the run
read: when the caller cannot read every entity, relationship, and property the
snapshot covers under current policy, markings, and subject scope, the response
is marked `withheld` with a reason and carries neither the snapshot nor its
digest. The response always has the same fields: `run_id`, `withheld`,
`reason`, `sha256`, `byte_size`, `schema_version`, `entity_count`,
`relationship_count`, `created_at`, and `snapshot`; the counts are computed
from the verified snapshot.

Migration 0619 moved every snapshot previously embedded in a run result into
this table after checking it against the run's recorded digest; the migration
fails and names any run whose snapshot does not reproduce its digest. When a
branch merges, the snapshots of the runs it promotes are relabelled to Main
with them.

## Adapter boundary

Ontology configuration determines which entities are frames, which geometry
belongs to an entity, the relationships among them, and which operations,
functions, agents, and policies may act on their state. Custom adapter code is
limited to validating geometry formats, calibrating coordinate transforms,
producing perception observations, and driving device- or simulator-specific
interfaces. Adapters call the same geometry and transform projection services;
they do not create private spatial state in entity properties.

## Simulated physical tasks

A worker-backed `resource_task` operation may use the `spatial_simulation`
driver. The operation type remains ontology configuration: named roles resolve
the carrier, payload and destination through the shared entity-reference
language, while configuration selects which role fills each simulator input,
the site model, target lifecycle states and timing parameters. The worker
resolves every role in the current project and branch, captures and verifies an
immutable world snapshot, records normal operation progress and cancellation,
and writes the resulting robot and item poses through
`spatial_frame_transforms`. The result retains the exact input snapshot ID and
content hash, so replay and comparison never depend on whatever the live world
looks like later.

The built-in driver is a deterministic kinematic simulator. It is suitable for
testing task dispatch, object handoff, lifecycle, audit, and timeline replay;
it does not model collision, dynamics, grasp feasibility, or control. A physics
engine or physical robot adapter can replace the driver while preserving the
same ontology operation and transform contracts.

Run proposed futures on a scenario project branch when the source world is
live. The simulator writes ordinary branch-scoped operational states and
spatial projections, so running a candidate on the live branch would make a
proposal indistinguishable from an observation. The local delivery seed uses
synthetic entities and may run on `main`; production proposals must preserve
the live branch as the observed source of truth.

For execution by a deployment-owned physical device, simulator, or other task
worker, a `resource_task` can select the generic `external_task` driver. Its
ontology configuration names a deployment-registered endpoint, generic task
type, named role arrays, bounded task parameters, and the applicable site
model. Endpoint URLs and credentials remain deployment configuration, so
ontology authors cannot turn an operation into an arbitrary server-side
request or expose an adapter token.

A resource role may name exact entity references or use an ontology capability
selector. The selector declares eligible entity types, the entity property that
carries that ontology's capabilities, required capability values, required
operational states, and the number of actors needed. Lodge orders eligible
entities deterministically, freezes the exact assignment when the operation is
queued, and revalidates it before execution. A newly available actor cannot
silently replace the approved assignment, and an assigned actor that becomes
ineligible fails the task instead of causing an unaudited substitution. The
operation result retains the considered, eligible, selected, and rejected
entity identities and rejection reasons.

Roles that represent exclusive actors may also declare a reservation state and
explicit success, failure, and cancellation states. Queueing locks the selected
entities and their operational-state rows, rechecks eligibility, and records
the reservation through the ordinary append-only state-transition lineage.
Another operation cannot claim the same actor from its prior available state.
Every normal terminal path releases or advances reservations as configured;
worker failure and abandoned-execution reconciliation run the same cleanup.
Cleanup changes only a reservation still owned by that operation, so it cannot
overwrite a newer state written after ownership changed. Roles without this
configuration remain shareable, which is appropriate for observers or agents
that can serve multiple tasks concurrently.

The external worker receives a verified immutable world snapshot and governed
entity identities. Lodge persists its progress, cooperatively cancels the exact
task, and projects each bounded observation batch through the same spatial
observation service used by physical sensor feeds. The worker may report only
entities and frames resolved into that task; cross-project, cross-branch, and
unrelated-entity observations fail closed.

Graph effects on a worker-backed resource task are deferred until the worker
reports success. The immutable task snapshot therefore contains the
pre-operation ontology, including relationships that the proposed action may
remove. A failed or cancelled task leaves those effects unapplied; a successful
task applies them in the terminal worker transaction and records the applied
effect audit in the operation result.

An external task may declare observation completion requirements against its
named ontology roles. Lodge binds those roles to the exact entities selected for
the run, reports requirement progress from retained evidence, and refuses a
worker's successful terminal status unless every required entity has the
configured observation count and number of distinct observers. Ambiguous
identity candidates count only when the ontology configuration explicitly
allows them. The completed operation retains the per-entity audit, so task
success means the requested evidence exists in Lodge rather than merely that an
adapter returned success.

The snapshot is not merely an ID in the task request. Lodge serializes the
complete snapshot with the same canonical encoding used for its content hash,
stages it as `inputs/world_snapshot.json`, and counts those bytes against the
endpoint's configured input limit. The external bridge verifies the staged
bytes and refuses a task unless the declaration's snapshot ID and SHA-256 match
the request provenance. This gives a planner or physics adapter the full frozen
belief state—including non-role entities and relationships—without database or
object-storage access.

The same transfer stages `inputs/world_assets.tar`. Its canonical manifest is
bound to the snapshot ID and hash and maps the original site-model source plus
every entity-owned GLB to task-local paths, sizes, and SHA-256 values. Identical
entity meshes are included once and referenced by every owning entity. Lodge
resolves every source file in the operation's tenant, project, and branch,
applies project disclosure policy, re-hashes the stored bytes, rejects changed
or missing geometry, and counts the complete archive against the endpoint byte
limit before submission. A runner can therefore assemble the observed scene
without Lodge storage credentials or unresolved storage paths.

Ontology configuration may also map named operation parameters to governed file
inputs. Lodge resolves those UUIDs only within the operation's project, tenant,
and visible branch overlay; verifies the recorded size, content type, complete storage
bytes, and SHA-256; and streams them to the deployment-configured adapter. The
adapter receives staged relative paths rather than Lodge storage credentials or
operator-supplied filesystem paths. Input identities and hashes remain on the
operation result for replay and audit.

External outputs follow the reverse boundary. A runner may declare a bounded
set of files under its task-local `outputs/` directory. The adapter re-hashes
each completed file before serving it; Lodge authenticates the download,
checks size, content type, and SHA-256 again, then stores the complete bytes as
normal branch-scoped governed files. The operation result records their Lodge
file IDs and source-run provenance. Adapter-local paths never become object
storage locators or ontology identity.

An external task may opt into a typed result projector with
`result_projection.kind: spatial_reconstruction` and the name of one governed
JSON output artifact. The `lodge.spatial-reconstruction.v1` document supplies
an evidence-backed pose plus exactly one box dimension set or named GLB output
for each entity. Entity IDs are restricted to the task root and resolved role
entities; GLB references resolve only through outputs downloaded for that same
task. The proposal FileAsset is the projection source, while the source site
model continues to own the render asset.

Output FileAssets, the immutable site-model revision, projection provenance,
operation success, and target-state transition commit together. Invalid
schemas, unrelated identities, missing geometry outputs, cancellation, or a
later operation error roll back the entire publication and compensate any
object-storage writes made by that transaction. Earlier append-only progress,
snapshots, and observation batches remain durable evidence.

The reference adapter under `integrations/isaac_sim` maps this generic protocol
to isolated Isaac Sim 6.x processes. It does not add simulator-specific
ontology types, product seeds, operation branches, or UI surfaces. See its
README for GPU-host deployment and runtime acceptance.

An external task may attach a hash-verified USD physics stage as an ordinary
governed file without turning a model definition into a second ontology
identity. The operation role still binds the normal Lodge entity. The adapter
resolves the matching `lodge:entityId` inside the physics stage and may select a
joint only beneath that entity, within authored limits. Observed geometry and
the candidate physics artifact retain separate provenance: the latter is an
execution hypothesis, not evidence that hidden mass, collision, or articulation
parameters were measured from the room scan.

Motion of an unmodeled child rigid body must not be projected as a new pose of
its parent ontology entity. For example, rotating an appliance door changes the
appliance lifecycle state and remains body-level operation evidence; it does
not move the appliance frame. A child requiring independent spatial history
must first be resolved as its own entity and connected through the ordinary
frame graph.

For a local demonstration, seed the room and delivery scenario with:

```bash
./scripts/dev-local-env.sh -- uv run --no-project --python 3.12 \
  --with-requirements backend/requirements.txt \
  python -m backend.scripts.seeds.seed_spatial_delivery_demo --project-id <project-id>
```

Open the Spatial view, select `Apartment delivery rover`, open Actions, propose
`Deliver assigned drink`, and run it. Select a recent one-minute timeline range
and replay it to see the rover pick up and deliver the bottle.

To compare an alternate future, check out the scenario project branch before
running its operations. In Spatial view, move the timeline to the scenario's
starting state and use **Pin comparison baseline**. Lodge freezes the complete
rendered placement set at that moment, so later-arriving observations cannot
silently change the pinned baseline. Scrub or play forward to
the candidate state. Lodge keeps the candidate geometry solid, renders changed
baseline geometry as a violet ghost, renders disappeared geometry in red, and
draws the displacement vector for every moved entity. The compact comparison
readout reports moved, appeared, and disappeared entity counts plus the maximum
displacement. Clearing comparison returns the canvas to ordinary replay. The
comparison never writes ontology state; it reads two governed points on the
currently selected branch timeline.

Completed physical actions that cite a `world_snapshot_id` expose **Compare
with verified input world** in their action history. That control loads the
operation's immutable, content-hash-verified snapshot as the baseline instead
of reconstructing the input from mutable live rows or browser memory. Current
entity and marking policy is reapplied to every complete frame path before any
snapshot geometry is returned. Spatial keeps the live or replayed state as the
candidate and shows the input label, capture time, hash prefix, moved objects,
appearances, disappearances and maximum displacement in the same comparison
surface.

External-task comparisons distinguish a shared input from a controlled physical
experiment. The shared immutable snapshot, site model, target, and metric units
are always verified. Executors may additionally return the versioned
`lodge.external-task-comparison-control.v1` attestation, containing content
hashes for task semantics, initial state, runtime world materialization,
physics, collision, sensing, timing, safety, and acceptance contracts. Lodge
reports the comparison as controlled only when every selected run supplies all
nine hashes and they match exactly; absent or different controls remain visible
as incomplete or different rather than being presented as an apples-to-apples
executor result.

## Fridge retrieval acceptance workflow

The fridge acceptance fixture joins the complete physical-world path: a
calibrated sensor observation materializes one rigid cup identity, a later
observation parents that same entity to a refrigerator frame, Lodge carries the
last known state forward without another sighting, an immutable world snapshot
records the nested frame and metric cup geometry, and the normal resource-task
operation can retrieve that exact entity in simulation.

Run it against a disposable local project:

```bash
./scripts/dev-local-env.sh -- uv run --no-project --python 3.12 \
  --with-requirements backend/requirements.txt \
  python -m backend.scripts.seeds.seed_fridge_world_acceptance --project-id <project-id>
```

The command prints the complete entity, mapping, operation, snapshot and hash
identifiers. In Spatial view, select **Virtual kitchen mobile manipulator**,
open Actions, and run **Retrieve observed object**. Open **Recent outcomes**
after it succeeds and choose **Compare with verified input world**, then inspect
the solid candidate, baseline ghosts and movement vectors. The verified input
still places **Marked kitchen cup** inside **Kitchen refrigerator**, even after
the live world advances.

This command writes deterministic fixture observations and geometry; it is not
a room scanner. Replace the fixture observations with calibrated camera or
scan payloads using the same active Hive mapping. The operation roles,
relationships, frame graph, snapshot and simulation contracts do not change.
