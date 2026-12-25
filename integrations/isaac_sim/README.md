# Lodge Isaac Sim bridge

This integration consumes Lodge's generic external-task protocol, runs one task
as an isolated NVIDIA Isaac Sim process, then returns controller progress and
observed entity poses. Lodge owns the task, entity identities, relationships,
lifecycle, audit record, and spatial timeline. Isaac owns physics, robot
control, grasping, collisions, and failure.

The included runners target Isaac Sim 6.x. The reference pick/place lane uses
NVIDIA's supported `FrankaPickPlace` controller. The ontology-bound articulated
transfer lane synchronizes collision geometry from the active USD physics stage
into cuMotion, plans every semantic transfer phase from measured articulation
state, and executes the resulting joint trajectories. Both are real controller
integrations, not a second Lodge kinematic simulator.

`motion_policy_executor.py` defines the executor boundary for learned and recorded Isaac
policies without changing that division of responsibility. Its observation and
joint-action contracts bind each inference to the operation run and immutable
world-snapshot hash. The exact policy checkpoint, configuration, observation,
raw action bytes, recurrent-state bytes, safety decision, and hashes are handed
to an evidence sink before an accepted action reaches the robot adapter. The
strict action schema deliberately has no task-success field: only the existing
external-task acceptance path may turn measured outcomes into Lodge state.

The `isaac.h1.navigate.v1` runner applies that boundary to NVIDIA's H1
flat-terrain policy. An ordinary ontology resource task supplies the single
mobile-resource and destination roles by name; their identities, frames, and
geometry still come from the frozen world snapshot. Snapshot schema version 5
also carries the exact world time represented by the site-model geometry; the
runner accepts versions 2 through 5 during the transition. The runner
instantiates the same verified environment used by other external tasks. It derives conservative
planar obstacle bounds from each entity's verified box or GLB geometry, inflates
them by the resource's ontology-authored footprint plus configured clearance,
and follows the shortest bounded visibility path. Measured lack of progress can
trigger only the configured number of replans; an unbounded obstacle set, missing
resource dimensions, blocked endpoint, or exhausted replan budget fails closed.
The runner keeps the H1 base trajectory and measured rigid-link poses as a
validated `lodge.spatial-outcome.v2` alternate future and never projects
simulated poses into canonical reality. The shared Spatial timeline replays the
governed robot GLB, its articulated links, sensor views, and contacts against
the exact verified input snapshot. Every visual node path is derived from the
validated active GLB scene rather than simulator or frontend naming guesses.
The task succeeds only when the
measured base remains upright and enters the configured planar tolerance. It
returns a bounded task report, complete hashed planning and replanning evidence,
plus a deterministic tar
containing every exact model input, model output, action, safety decision, and
per-inference evidence record. Lodge imports all four as normal operation-linked
file assets. The complete replay is stored in `spatial-outcome.json`; the
bounded terminal task result carries only its governed artifact reference so
bridge status limits cannot silently truncate visual evidence. Deployment-local
evaluator overrides never enter planner inputs;
paths use the immutable Lodge belief while physics may still test them against a
different hidden world.

The `isaac.franka.learned_open_drawer.v1` and
`isaac.franka.recorded_open_drawer.v1` tasks share one physical runner, robot,
articulated Sektion cabinet, measured-state safety gate, evidence sink, and
acceptance contract. The runner accepts ordinary ontology role names for the
manipulator, cabinet, moving drawer, and requested open pose, but fails closed
unless their relative transform is inside the governed controller domain.
The learned task applies NVIDIA's trained Franka drawer policy through the
common motion-policy boundary.
It preserves every raw 31-value model observation and eight-value network
output and maps the eight policy actions with NVIDIA's native default-position
offset semantics. The ninth articulation joint follows the policy-controlled
finger through the asset's mimic relationship. Lodge preserves bounded command
overshoot rather than rewriting trained actions, and records both the raw tensors
and applied named targets before actuation. The measured drawer
joint produces normal observations, a spatial outcome trajectory, and generic
goal-error and duration metrics tied to the exact input snapshot. This adapter
does not claim that the policy transfers to arbitrary cabinet or refrigerator
geometry.

The recorded task consumes a governed `recorded-motion.json` file derived from
a complete accepted learned-motion evidence archive. The canonical artifact is
bound to the exact world-snapshot ID and hash, source-evidence manifest hash,
joint identity, and contiguous target sequence. Playback cannot directly
actuate the robot: every recorded target re-enters the same measured-state
safety and evidence boundary. Both results preserve one inspectable
controlled-experiment manifest and nine derived hashes covering the task,
initial state, world materialization, physics, collisions, sensing, timing,
safety, and acceptance. The paired gate independently recomputes every hash
from each manifest. Controller identity is the only deliberately variable
dimension.

Converted GLB references are normalized from the asset USD's declared
`metersPerUnit` into the active Isaac stage before collision and bound
calculation. Missing, non-finite, or extreme unit metadata fails the task; the
adapter does not assume that converter coordinates are already meters.

Robot visuals use the same governed geometry-binding path as every other
entity. Export a simulator-owned USD visual once with
`export_visual_asset.py`, import the resulting GLB as an entity geometry asset,
and let Lodge persist its active-scene node manifest. The runtime may report
motion only for paths in that manifest. Spatial view applies measured
robot-root-local link transforms to the loaded GLB and reports a visible replay
geometry mismatch when any governed path cannot be resolved; it never replaces
missing robot geometry with an invented product-code proxy.

The native runners publish progress before and after Kit initialization. The
bridge launches Kit through `process_launcher.py`, which gives each task an
isolated process group without resolving Isaac's launcher symlink, and may retry
only an executor that stalls during the bounded initialization or loading
stages. Cancellation always targets the exact task process or process group.
If the host distribution no longer provides an ABI-compatible `libxml2.so.2`,
run Isaac with an isolated compatibility-library directory on
`LD_LIBRARY_PATH`; do not replace or symlink the host's newer ABI. This is a
host runtime prerequisite and does not alter replay inputs or evidence.

`isaac.world.observe.v1` runs the same configurable ontology-bound sensor fleet
without coupling perception to a manipulation controller. Fixed or actively
moved observers sample every eligible entity in the frozen scene through PhysX
line-of-sight queries, then apply the existing deterministic dropout, noise, and
identity-resolution models. Each emitted pose retains the observer entity ID;
ordinary operation observation requirements decide which targets and evidence
counts are acceptable. The task never creates entities or edits its input
snapshot. Lodge projects accepted observations after completion, and any later
operation receives a newly captured immutable snapshot.

A sensor may also declare a bounded `coverage_ray_grid`. The runner casts that
grid directly against the active PhysX stage, including collision geometry that
does not yet have an ontology identity. It emits ordinary external-task
`coverage` observations with the measured origin, clear endpoint or first-hit
endpoint, frame, observer, timestamp, and confidence. Lodge retains those rays
as append-only evidence; the runner does not voxelize unknown volume, generate
entities, or promote occupied endpoints into canonical geometry. The grid is
limited to 4,096 rays per sensor sample and the full fleet to 10,000 planned
rays per task.

External-task operations may declare bounded `result_metric_requirements` in
their ordinary ontology operation configuration. Each requirement names a
numeric executor metric, its display name and unit, and a minimum, maximum, or
both. A runner reports measurements under `execution_metrics`; Lodge validates
the complete set, calculates pass or failure itself, and persists a
`lodge.external-task-metric-evaluation.v1` audit record. Executor-provided
success flags are never acceptance authority. A failed requirement preserves
the complete worker result and failed evaluation on the operation run, but
prevents graph effects from executing. Runners may report diagnostics without
configured requirements, but Lodge does not misrepresent those values as an
acceptance evaluation.

An external-task operation may also name an optional
`world_snapshot_parameter`. When that run parameter is absent, Lodge captures
the current verified world as usual. When it contains a snapshot ID, Lodge
reuses that exact immutable snapshot only after verifying its hash and exact
tenant, project, branch, and site-model scope. This lets multiple ontology
operations evaluate alternate executors from one identical belief without
copying simulator state or treating an equal-but-new snapshot as the same
input.

## Requirements

- Linux with an NVIDIA RTX GPU and supported driver. Isaac Sim does not run on
  Apple Silicon, and its container is Linux-only.
- Docker with NVIDIA Container Toolkit, or a native Isaac Sim 6.x installation.
- A private network path between Lodge and the bridge.
- TLS and authentication at the reverse proxy for any non-loopback bridge URL.
  NVIDIA's own remote streaming deployment is not authenticated or encrypted by
  default, so it must not be exposed directly to the Internet.

NVIDIA installation references:

- [Isaac Sim system requirements](https://docs.isaacsim.omniverse.nvidia.com/latest/installation/requirements.html)
- [Isaac Sim container installation](https://docs.isaacsim.omniverse.nvidia.com/latest/installation/install_container.html)
- [Franka pick-and-place controller](https://docs.isaacsim.omniverse.nvidia.com/latest/core_api_tutorials/tutorial_core_adding_manipulator.html)

## Required real-runtime gate

Before merging a runner change, execute the acceptance harness inside the exact
Isaac Sim 6.x image or native installation that will run the bridge:

```bash
mkdir -p "$PWD/.isaac-acceptance"

docker run --rm --gpus all \
  -e ACCEPT_EULA=Y \
  -e PRIVACY_CONSENT=Y \
  -v "$PWD/integrations/isaac_sim:/workspace/isaac-bridge:ro" \
  -v "$PWD/.isaac-acceptance:/workspace/acceptance" \
  --entrypoint bash \
  nvcr.io/nvidia/isaac-sim:6.0.1 \
  -lc 'python3 /workspace/isaac-bridge/validate_runtime.py \
    --isaac-python /isaac-sim/python.sh \
    --output-dir /workspace/acceptance/franka-$(date -u +%Y%m%dT%H%M%SZ)'
```

The command passes only when the real controller reports Isaac Sim 6.x, emits
robot and payload poses, observes the in-range environment fixture through an
actual PhysX line-of-sight query, rejects the out-of-range fixture, completes
within the frame/time budgets, and leaves the payload within 5 cm of the
configured destination. It preserves the complete request, event stream,
stdout, stderr, GPU inventory, runtime version, sensor configuration, final
pose, exact source revision, frozen belief and world-asset hashes, random seed,
and SHA-256 evidence in a new timestamped directory. Attach
`acceptance.json` to the PR and retain the full directory as the runtime audit
artifact. A fake executor or a controller result without the final physical
pose does not satisfy this gate.

The learned Franka adapter has its own real-policy gate:

```bash
python3 integrations/isaac_sim/validate_franka_learned_drawer.py \
  --isaac-python "$HOME/.local/share/isaacsim-6.0.1/bin/python" \
  --output-dir "$HOME/lodge-training/benchmarks/isaac-learned-drawer/acceptance/$(date -u +%Y%m%dT%H%M%SZ)"
```

Run it under the workstation GPU lock. It passes only when the installed NVIDIA
policy moves the articulated Sektion drawer to the ontology-authored target from
the exact staged world snapshot. The gate independently checks the measured
drawer observations, spatial trajectory, task report, output declarations, and
every contiguous raw model-input/model-output evidence record before writing its
acceptance manifest.

The controlled learned-versus-recorded gate runs both motion sources against
the exact same staged world and rejects any changed control dimension:

```bash
python3 integrations/isaac_sim/validate_franka_drawer_pair.py \
  --isaac-python "$HOME/.local/share/isaacsim-6.0.1/bin/python" \
  --output-dir "$HOME/lodge-training/benchmarks/isaac-franka-drawer-pair/acceptance/$(date -u +%Y%m%dT%H%M%SZ)"
```

The second arm is generated mechanically from the first arm's accepted evidence;
it is an open-loop deterministic replay baseline, not a general motion planner.
The pair passes only when both executions reach the same acceptance target with
identical snapshot and control attestations, identical action counts, and intact
source-evidence lineage.

To measure the value of evidence-seeking motion rather than merely proving that
it runs, execute the paired fixed-view and active-perception gate:

```bash
python3 integrations/isaac_sim/validate_active_perception_evaluation.py \
  --isaac-python "$HOME/.local/share/isaacsim-6.0.1/bin/python" \
  --output-dir "$HOME/lodge-training/benchmarks/isaac-active-perception/acceptance/$(date -u +%Y%m%dT%H%M%SZ)"
```

Both arms use the same frozen world snapshot, hidden evaluator world, controller,
sensor noise/dropout models, and source revision. The fixed arm keeps both
observers stationary; the active arm executes the ontology-configured
next-best-view plans. The gate rejects any other request difference and writes
complete per-arm evidence plus `comparison.json`. It currently scores the
physical sensing task: the fixed views must remain blind to the hidden target,
while both moving observers must localize it within their governed noise bounds.
Manipulation success is retained in both arms as a control and is not claimed as
the source of the measured gain. The harness pauses briefly between arms because
consecutive native Kit processes otherwise contend during runtime teardown.

The payload-replan evaluation makes the sensed state task-relevant:

```bash
python3 integrations/isaac_sim/validate_active_perception_evaluation.py \
  --evaluation-target payload-replan \
  --isaac-python "$HOME/.local/share/isaacsim-6.0.1/bin/python" \
  --output-dir "$HOME/lodge-training/benchmarks/isaac-payload-replan/acceptance/$(date -u +%Y%m%dT%H%M%SZ)"
```

The deployment-only evaluator moves the physical payload away from Lodge's
frozen pose without changing the request snapshot. Both arms execute a bounded
pre-action sensing phase. The fixed arm must retain the stale pickup pose and
miss; the active arm must retain source-attributed payload evidence, select the
highest-confidence measured pose, change its pickup plan, and place the physical
payload within tolerance. The controller sees the governed planned pose during
approach; direct physical pose access is enabled only after the grasp phase for
placement calibration. The paired artifact rejects success unless the active
arm improves the final physical payload error under identical hidden-world,
asset, controller, and sensor-model hashes.

The cross-operation persistence gate proves that the corrected belief survives
the process boundary. It runs one sensing-and-hold operation through Lodge,
projects its source-attributed observations, captures a new immutable snapshot,
then launches a second Isaac process with sensing disabled. The second process
must receive the corrected snapshot and complete the delivery from that pose:

```bash
export LODGE_REAL_ISAAC_PYTHON="$HOME/.local/share/isaacsim-6.0.1/bin/python"
export LODGE_REAL_ISAAC_CODE_REVISION="$(git rev-parse HEAD)"
export LODGE_REAL_ISAAC_RESULT_PATH="$PWD/.isaac-acceptance/two-stage/result.json"

make dev-local-db
OMNI_KIT_ACCEPT_EULA=YES PRIVACY_CONSENT=Y \
  ./scripts/dev-local-env.sh -- \
  uv run --no-project --python 3.12 \
    --with-requirements backend/requirements.txt \
    --with-requirements backend/requirements-dev.txt \
    pytest backend/tests/integration/network/test_real_isaac_snapshot_replanning.py -q \
      --basetemp "$PWD/.isaac-acceptance/two-stage/pytest"
```

The gate is skipped unless `LODGE_REAL_ISAAC_PYTHON` is explicit. Its result
records both operation IDs, stale and corrected snapshot IDs/hashes, request and
event-stream hashes, observation count, corrected pose, evaluator hash, and
final physical error. Preserve the full pytest base directory with the result;
it contains both staged requests, world inputs, task reports, and event streams.
The sensing operation sets `emit_payload_state_observations` to false, so its
corrected payload transform must come from a named ontology observer rather than
later controller telemetry. Ordinary pick/place tasks default this setting to
true and continue to report payload state.

For the native pip installation, set `OMNI_KIT_ACCEPT_EULA=YES` in the
acceptance environment. `ACCEPT_EULA=Y` is the container variable and does not
suppress the native Kit bootstrap prompt.

The PR gate also requires one normal Lodge operation against that same bridge.
Its persisted generic external-task result must contain a verified world
snapshot ID and hash, a positive observation count, and the real
`FrankaPickPlace` result returned as opaque adapter output. Inspect the operation
input snapshot in Spatial view, then compare it with the completed live timeline
to confirm the projected payload pose. The standalone harness proves the Isaac
runtime; the Lodge operation proves the authenticated end-to-end ontology path.
Both must pass.

H1 runner changes additionally require the full ontology-to-runtime gate. It is
skipped unless the exact native Isaac launcher is supplied:

```bash
export LODGE_REAL_ISAAC_PYTHON="$HOME/.local/share/isaacsim-6.0.1/bin/python"
export OMNI_KIT_ACCEPT_EULA=YES

make dev-local-db
./scripts/dev-local-env.sh -- bash -c \
  'TEST_DATABASE_URL="$LODGE_TEST_DATABASE_URL" \
   uv run --no-project --python 3.12 \
     --with-requirements backend/requirements.txt \
     --with-requirements backend/requirements-dev.txt \
     pytest backend/tests/integration/network/test_real_isaac_h1_navigation.py -q'
```

This gate creates a real ontology operation and spatial snapshot, dispatches it
through the authenticated bridge, places governed obstacle geometry across the
direct route, runs the learned policy on the GPU through a non-straight waypoint
plan, verifies that canonical entity state remains unchanged, validates the
complete replayable trajectory, verifies clearance from the obstacle, and
verifies all three complete output artifacts. A standalone policy trajectory
does not satisfy this gate.

The cross-operation discovery gate proves that sensed physical state changes a
later learned task without mutable simulator-side state:

```bash
export LODGE_REAL_ISAAC_PYTHON="$HOME/.local/share/isaacsim-6.0.1/bin/python"
export OMNI_KIT_ACCEPT_EULA=YES

make dev-local-db
./scripts/dev-local-env.sh -- bash -c \
  'TEST_DATABASE_URL="$LODGE_TEST_DATABASE_URL" \
   uv run --no-project --python 3.12 \
     --with-requirements backend/requirements.txt \
     --with-requirements backend/requirements-dev.txt \
     pytest backend/tests/integration/access/test_real_isaac_discovered_obstacle_navigation.py -q'
```

The first operation observes an evaluator-displaced entity through an
ontology-selected sensor, persists source-attributed entity evidence, casts a
bounded coverage grid against the same PhysX stage, and verifies every emitted
coverage ray through Lodge's governed replay API. The second operation must
receive a different verified snapshot containing the measured entity pose,
plan a non-direct route around it, and execute the route with the learned H1
policy. Reusing one Isaac process, passing evaluator truth in the request,
skipping persisted coverage replay, or planning from the stale snapshot does
not satisfy this gate.

## Start the bridge in the Isaac container

From the repository root on the GPU host:

```bash
export LODGE_ISAAC_BRIDGE_TOKEN="$(openssl rand -hex 32)"
mkdir -p "$PWD/.isaac-bridge-state"

docker run --rm --gpus all --network host \
  -e ACCEPT_EULA=Y \
  -e PRIVACY_CONSENT=Y \
  -e LODGE_ISAAC_BRIDGE_TOKEN \
  -v "$PWD/integrations/isaac_sim:/workspace/isaac-bridge:ro" \
  -v "$PWD/.isaac-bridge-state:/workspace/state" \
  --entrypoint bash \
  nvcr.io/nvidia/isaac-sim:6.0.1 \
  -lc '/isaac-sim/python.sh /workspace/isaac-bridge/bridge_server.py \
    --host 127.0.0.1 --port 8211 \
    --state-dir /workspace/state \
    --isaac-python /isaac-sim/python.sh'
```

Bind the bridge to loopback and expose it through an authenticated HTTPS reverse
proxy or private tunnel. The Bearer token is still required even behind that
boundary. The bridge permits one GPU task at a time, rejects conflicting work,
persists task evidence under the state directory, and terminates only the exact
Isaac process group associated with a cancelled task. It also terminates an
executor that exceeds the bridge's 30-minute default wall-clock deadline; set
`--execution-timeout-seconds` when a deployment needs a different bounded limit.

## Configure Lodge

External task endpoints are deployment configuration, never ontology-editable
URLs or secrets. Configure the public endpoint id, HTTPS URL, and token as one
Pydantic JSON setting:

```bash
export LODGE_EXTERNAL_TASK_ENDPOINTS='{
  "isaac-franka": {
    "url": "https://isaac.internal.example",
    "token": "replace-with-the-same-32-character-or-longer-token",
    "max_input_bytes": 536870912,
    "max_output_bytes": 536870912,
    "artifact_transfer_timeout_seconds": 300
  }
}'
```

The standard Lodge `_FILE` and `_REF` setting indirections may be used instead
of placing this JSON directly in the environment.

Create the entities, relationships, geometry, roles, and operation through the
same public ontology SDK used by any physical-device integration. Configure the
resource task with `driver: external_task`, endpoint id `isaac-franka`, one of
the task types allowlisted by this bridge, and a ready site-model id. Do not add
an Isaac-specific ontology type, product seed, operation branch, or UI surface.

The reference pick/place runner accepts a `line_of_sight_sensor` task parameter
as either one sensor object or a bounded list. Each sensor binds one scene
entity through its configured observer role and carries its own local origin,
forward direction, cone field of view, range, sampling cadence, and confidence.
At each sample it considers only non-role entities in the frozen Lodge snapshot
and emits a pose only when the target collider is the first PhysX ray hit. By
default this models an externally resolvable identity such as a fiducial or
equivalent tracker; it does not claim that a semantic vision model inferred
identity. An optional identity model can instead declare symmetric candidate
sets. Seeing any member emits one stable detection ID, the complete candidate
likelihoods, and the measured pose without emitting the collider's entity ID.
The sensor configuration and identity assumption are retained in the task report.
Target checks share an explicit per-task work limit across the full sensor
fleet; exceeding it fails the task instead of silently dropping entities from
the observation field. Observer role identities must be unique.

Sensor-produced observations also carry the observer entity identity. Lodge
validates that identity against the same frozen snapshot and preserves it in the
observation's stable source locator alongside the operation run and effect
index. Controller self-state observations omit the field. This keeps evidence
from different cameras, robots, or trackers independently attributable without
introducing a simulator-specific provenance path. The task report keeps one
entry per configured sensor, including its independently selected viewpoint,
sample count, target-check count, and observed entity identities.

## Separate evaluator truth from Lodge belief

Active-perception evaluation may place observable non-role entities at a
deployment-local physical pose that differs from the frozen Lodge belief. Set
both variables on the Isaac bridge process; runners inherit them, but neither
value enters the Lodge request or world snapshot:

```bash
export LODGE_ISAAC_EVALUATOR_WORLD=/srv/isaac/worlds/room-a.json
export LODGE_ISAAC_EVALUATOR_WORLD_SHA256=<lowercase-sha256>
```

The bounded canonical JSON manifest uses schema
`lodge.isaac-evaluator-world.v1`, declares an `externally_resolvable` identity
assumption, and maps existing belief entity UUIDs to hidden physical poses and,
for boxes, dimensions. Unknown entities, role entities, the facility root,
symlinks, non-canonical JSON, unsupported fields, and hash mismatches fail the
task. The runner reports only the evaluator world ID, hash, identity assumption,
and override count. It does not return hidden poses through task results.

This fixture is evaluator-only simulation infrastructure. Planning still reads
the verified Lodge scene, while PhysX and configured sensors interact with the
overridden stage. Real device endpoints leave these variables unset because the
physical environment itself supplies reality.

## Belief-driven active viewpoints

A line-of-sight sensor can request a bounded next-best-view search through the
same generic operation parameters:

```json
{
  "line_of_sight_sensor": {
    "observer_role": "observer",
    "local_forward": [1.0, 0.0, 0.0],
    "field_of_view_degrees": 40.0,
    "max_range_m": 2.0,
    "measurement_model": {
      "seed": 1701,
      "dropout_probability": 0.2,
      "position_noise_max_m": 0.015
    },
    "identity_model": {
      "candidate_sets": [{
        "detection_id": "camera-track-7",
        "candidates": [
          {"entity_id": "00000000-0000-4000-8000-000000000001", "likelihood": 0.55},
          {"entity_id": "00000000-0000-4000-8000-000000000002", "likelihood": 0.45}
        ]
      }]
    },
    "active_viewpoint": {
      "target_entity_ids": ["00000000-0000-4000-8000-000000000001"],
      "candidate_count": 16,
      "standoff_m": 0.8,
      "height_offset_m": 0.2,
      "clearance_m": 0.1,
      "motion_frames": 30
    }
  }
}
```

For coordinated sensing, the value may instead be a list of up to eight such
objects. Each item may use a different single-entity ontology role, or multiple
items may address one capability-selected role with `observer_index`. The index
is zero-based in the role's frozen assignment and must identify an assigned
entity; duplicate observer identities are rejected. This changes cardinality
only; it does not introduce an Isaac-specific operation, ontology type, or
evidence surface. When a visible target belongs to an ambiguity candidate set,
runtime reports identify it only by the public detection ID; they do not
disclose which candidate supplied the physical collider hit.

The optional measurement model makes imperfect evidence deterministic and
auditable. Dropout is evaluated independently for each observer, sample
sequence, and candidate entity. Retained pose measurements receive independent
uniform position error bounded on every axis by `position_noise_max_m`. A seed
is mandatory whenever the model is configured; implicit randomness is rejected.
The per-observer report retains the exact model and seed, candidate/emitted/
dropped counts, and a SHA-256 digest of the ordered dropped-measurement keys.
Together with the frozen world, sampling cadence, source identity, and model
version, this permits replay without inflating the task report with one record
per missing measurement. Emitted observations remain ordinary source-attributed
ontology evidence; simulator truth is never added to them.

Identity candidate sets contain two to 32 unique frozen-world entities, do not
overlap within one sensor, and have likelihoods that sum to one. Invalid
configuration fails closed. For ambiguous detections, dropout sampling and its
audit digest are keyed by the public detection ID rather than the internally
hit collider. Resolved-identity summaries also omit the collider. These rules
prevent measurements, reports, and deterministic replay metadata from becoming
side channels for hidden simulator identity. Lodge retains the candidate set as
append-only spatial evidence and does not project a rigid transform until
identity is resolved elsewhere in the ontology.

The adapter generates a deterministic ring of candidate sensor origins around
the target belief, aims the configured local sensor axis, rejects endpoints and
straight-line paths that intersect known box geometry, estimates target
visibility against the frozen scene, then selects maximum expected coverage and
minimum travel distance. Target identities must already exist in the verified
world snapshot. Candidate, target, and motion work are bounded.

Each selected observer frame is executed as a distinct kinematic stage
transform and emitted as ordinary entity pose observations. Every per-sensor
result records the selected pose, visible target identities, motion model, and
a SHA-256 hash of that observer's exact belief-derived planning inputs. This
motion model screens known ontology box geometry only; it does not claim
collision clearance against unmodeled mesh surfaces or dynamic feasibility for
a particular drone, mobile base, or arm. A hardware-specific adapter remains
responsible for its own geometry, kinematics, and controller constraints.

Evaluator-world configuration is never imported by the viewpoint planner. It is
applied only after planning at physical stage construction, so acceptance can
prove that a belief-derived action encounters different hidden physical truth.

An operation may bind governed files to adapter inputs without exposing object
storage credentials or accepting arbitrary paths. Each `input_artifacts` entry
maps a stable adapter name to one operation parameter and may restrict accepted
content types:

```json
{
  "input_artifacts": [
    {
      "name": "observations.zip",
      "parameter": "observation_file_id",
      "content_types": ["application/zip"]
    }
  ]
}
```

The parameter value is a normal branch-scoped Lodge file UUID. The worker
verifies its project, tenant, selected branch, size, content type, storage bytes,
and SHA-256 before streaming it to the configured bridge. The bridge stages it
under the operation-run directory, verifies the stream again, and permits the
runner to read only the declared relative `inputs/<name>` path. The complete
file identity and hash remain in the operation result.

Runners return files by writing beneath their task-local `outputs/` directory
and including strict `output_artifacts` declarations in the terminal result.
The bridge verifies the complete bytes before serving them. Lodge streams and
verifies them again, then creates ordinary branch-scoped file assets linked to
the source operation run. A result cannot provide an object-storage key,
external URL, or arbitrary host path.

The operation remains cancellable while Isaac runs. Controller progress appears
on the operation. Real observations use the normal ontology evidence,
projection, and timeline contracts; simulated outcomes remain non-mutating
operation evidence and replay through that same timeline. Each request is grounded in a verified
immutable world snapshot. Lodge always stages the complete canonical snapshot
as `inputs/world_snapshot.json`; the declaration identifies the snapshot row and
must carry the same SHA-256 as the task request. The bridge refuses missing,
mismatched, incomplete, or changed snapshot bytes. Its ID and content hash
remain on the operation result and every resulting spatial projection run.
Lodge also stages `inputs/world_assets.tar`, whose manifest binds the original
site-model source and deduplicated entity GLBs to that snapshot. The bridge
requires both correlated inputs, so an Isaac runner never has to interpret a
Lodge object-storage path or fetch mutable scene data after task submission.
Before starting physics, the runner verifies the canonical snapshot hash, every
archive member, inner size and hash declarations, site-model identity, entity
geometry bindings, frames, relationships, and task-role identities. It rejects
links, traversal, duplicate or undeclared files, mismatched geometry, and roles
that reference entities outside the snapshot. Verified assets are written
without generic archive extraction beneath the task-local `world/` directory,
along with a canonical `world/scene.json`. Role names select entities; entity
state, transforms, and geometry always come from the frozen Lodge snapshot.

The Isaac runner converts the verified GLB site model into a non-colliding USD
visual reference, then instantiates every non-role entity with geometry at its
resolved world pose. Box geometry becomes a static collider; entity GLBs are
converted to referenced USD and their meshes receive static collision. Task
role entities are excluded from this environment layer because the controller
owns their physical bodies. The terminal controller result records the site
model prim, every instantiated or skipped entity identity, and the collider
count so runtime acceptance can prove the complete scene was loaded.

## Import a complete installed Isaac environment

Capture and export commands accept an asset path relative to Isaac's installed
asset root. Absolute paths and parent-directory traversal are rejected. Run
both commands with the exact Isaac Python installation that owns the source
USD and its referenced assets:

```bash
ISAAC_PYTHON="$HOME/.local/share/isaacsim-6.0.1/bin/python"
ENVIRONMENT_PATH="Isaac/Environments/Simple_Warehouse/full_warehouse.usd"
ARTIFACT_ROOT="$HOME/lodge-training/benchmarks/isaac-environments/$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p "$ARTIFACT_ROOT"
OMNI_KIT_ACCEPT_EULA=YES PRIVACY_CONSENT=Y \
  "$ISAAC_PYTHON" integrations/isaac_sim/capture_environment.py \
    --environment-path "$ENVIRONMENT_PATH" \
    --output-dir "$ARTIFACT_ROOT/evidence" \
    --headless

OMNI_KIT_ACCEPT_EULA=YES PRIVACY_CONSENT=Y \
  "$ISAAC_PYTHON" integrations/isaac_sim/export_environment_glb.py \
    --environment-path "$ENVIRONMENT_PATH" \
    --output "$ARTIFACT_ROOT/environment.glb" \
    --headless
```

The evidence directory preserves calibrated RGB and metric-depth views, camera
intrinsics and poses, a bounded entity inventory, and a capture manifest. The
GLB export preserves the authored hierarchy and restores constant USD material
colors that Isaac's converter omits when no texture is present.

Import the GLB through Lodge's normal branch-scoped ontology and site-model
path. The importer creates one generic `physical_asset` entity for every
authored visible object root, relates it to the selected facility, embeds each
stable Lodge entity ID into that object's GLB node, validates the new immutable
site-model revision, and activates it only after validation succeeds:

```bash
./scripts/dev-local-env.sh -- \
  uv run --no-project --python 3.12 \
    --with-requirements backend/requirements.txt \
    python backend/scripts/integrations/import_spatial_environment_glb.py \
      --project-id "$PROJECT_ID" \
      --project-branch-id "$PROJECT_BRANCH_ID" \
      --facility-entity-id "$FACILITY_ENTITY_ID" \
      --source "$ARTIFACT_ROOT/environment.glb" \
      --environment-key "$ENVIRONMENT_PATH" \
      --name "Isaac environment"
```

The environment path and display name are operator inputs, not product-code
scenario switches. Re-importing the same environment on the same branch reuses
entities by authored GLB node index while producing a new immutable site-model
version. Spatial view renders the complete source scene; selecting an authored
object opens its ordinary ontology entity inspector.

## Residential discovery benchmark

The residential benchmark provides a physically executable room for testing
world-model discovery without embedding a scene, seed, or simulator assumption
in Lodge product code. It composes NVIDIA Residential SimReady assets into a
USD stage, preserves each appliance or object as a stable entity, validates all
joint targets, anchors fixtures with physical fixed joints, and lets movable
objects settle through PhysX contact.

The benchmark separates what the reconstruction system may observe from what
the evaluator knows:

- `sensor_packet.json` lists calibrated camera poses and the RGB/depth files
  available to reconstruction.
- `sensors/` contains only RGB and metric depth observations.
- `evaluator/` contains semantic masks and labels used to score reconstruction;
  these paths are deliberately absent from the sensor packet.
- `manifest.json` contains the hidden entity registry, rigid bodies, joints,
  physics materials, exact poses, bounds, artifact hashes, and contact checks.
- `residential_scene.usda` is a flattened, hash-inventoried physical reference
  stage. It carries the same stable Lodge entity identities as the observed
  world while keeping the physics hypothesis separate from observed geometry.

Run the acceptance gate on the Linux GPU host after accepting NVIDIA's Isaac
Sim license through the normal installation flow:

```bash
export OMNI_KIT_ACCEPT_EULA=Y
export PRIVACY_CONSENT=Y

python3 integrations/isaac_sim/validate_residential_benchmark.py \
  --isaac-python "$HOME/.local/share/isaacsim-6.0.1/bin/python" \
  --output-dir "$HOME/lodge-training/benchmarks/isaac-residential-discovery/acceptance/$(date -u +%Y%m%dT%H%M%SZ)"
```

The gate fails on missing or dangling articulations, insufficient rigid bodies,
an unflattened stage, Isaac error logs, bad artifact hashes, incomplete camera coverage, leaked
evaluator semantics, failed gravity/contact checks, or more than 2 mm of pose
drift during multiview capture. Benchmark artifacts use NVIDIA-provided Isaac
assets for internal development and evaluation; they are not bundled with or
redistributed by Lodge.

The generic `isaac.articulation.command.v1` runner accepts that physics stage as
the governed `physics_scene.usda` operation input. It locates exactly one entity
using the ordinary `articulation` role and the stage's `lodge:entityId`, then
selects a movable joint beneath that entity by joint type, axis, and stable
zero-based ordinal. Target position and drive settings are bounded and must fit
the joint limits authored in the attested stage. The runner will not accept an
arbitrary prim path, a joint crossing an entity boundary, changed input bytes,
or an entity identity absent from the stage. It accepts inspectable USDA only
and rejects external asset-path tokens or USD composition dependencies before
the stage opens. The benchmark flattens references and removes render-only
external asset attributes from its execution stage; captured RGB/depth evidence
is produced before that physics-only freeze.

Rigid-body trajectory samples are retained in the operation result as physics
evidence. They are deliberately not emitted as spatial observations of the
parent entity: rotating an appliance door must not move the appliance's Lodge
identity. The operation lifecycle records the parent state change. A door that
needs independent tracking must first exist as its own ontology entity.

The residential articulation acceptance drives an actual refrigerator door
joint through the full Lodge operation lifecycle and fails unless the selected
rigid body rotates by at least 30 degrees:

```bash
LODGE_REAL_ISAAC_PYTHON="$HOME/.local/share/isaacsim-6.0.1/bin/python" \
LODGE_REAL_ISAAC_PHYSICS_SCENE=/path/to/residential_scene.usda \
LODGE_REAL_ISAAC_RESULT_PATH=/path/to/result.json \
./scripts/dev-local-env.sh -- uv run --no-project --python 3.12 \
  --with-requirements backend/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  pytest backend/tests/integration/network/test_real_isaac_articulation_operation.py -q
```

This is actuator-level validation, not a claim that a robot grasped the door.
It proves that an ontology-bound operation can select and move real articulated
asset geometry while preserving the parent entity pose and transitioning its
ordinary lifecycle state.

The contained-retrieval acceptance extends that boundary across two fresh
Isaac processes. The first opens the refrigerator, proves that two configured
observers cannot see the cup while it is closed and can resolve it afterward,
projects their observations into a corrected immutable Lodge snapshot, and
emits a composition-closed continued stage. The second consumes the exact
stage and corrected snapshot, requires a PhysX raycast contact path to the
ontology-bound cup, verifies a clear transfer path, moves it with a kinematic
vacuum end-effector proxy, releases it onto a configured destination, and
checks the settled error. Lodge deletes the cup's `contained_by` relationship
only after that worker succeeds.

```bash
LODGE_REAL_ISAAC_PYTHON="$HOME/.local/share/isaacsim-6.0.1/bin/python" \
LODGE_REAL_ISAAC_PHYSICS_SCENE=/path/to/residential_scene.usda \
LODGE_REAL_ISAAC_RESULT_PATH=/path/to/result.json \
./scripts/dev-local-env.sh -- uv run --no-project --python 3.12 \
  --with-requirements backend/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  pytest backend/tests/integration/network/test_real_isaac_contained_retrieval.py -q
```

The vacuum runner is an end-effector contact-and-transfer proxy, not a robot-arm
kinematics or grasp-planning claim. It exercises the same ontology, sensing,
immutable continuation, collision-query, release, evidence, and post-success
effect contracts as the articulated Franka runner without claiming arm motion.

## Protocol

The authenticated protocol is `lodge.external-task.v1`:

- `POST /v1/tasks` submits an idempotent task keyed by the Lodge operation-run
  UUID, a generic task type, ontology-resolved role arrays, a root frame, opaque
  JSON parameters, immutable snapshot provenance, and the required staged
  `world_snapshot.json` and `world_assets.tar` declarations.
- `PUT /v1/task-inputs/{id}/{name}` stages one authenticated, size-bounded,
  SHA-256-verified input before submission. Retries with the same identity are
  idempotent; changing an existing input fails closed.
- `GET /v1/task-outputs/{id}/{name}` streams one declared output only after
  successful task completion and bridge-side size and SHA-256 verification.
- `GET /v1/tasks/{id}?after=<cursor>` returns bounded incremental observations,
  progress, and terminal output.
- `POST /v1/tasks/{id}/cancel` terminates that task's exact process group.
- `GET /v1/health` provides an unauthenticated liveness check without exposing
  task or scene data.

Every observation names a frame UUID frozen into the task world snapshot, uses
metres and an XYZW quaternion, and includes a timezone-aware timestamp. A
resolved observation names one entity UUID. An ambiguous observation instead
declares `observation_kind: ambiguous`, a stable `detection_id`, and two to 32
unique candidate entity UUIDs with bounded likelihoods. This includes non-role
environment entities discovered by simulated or physical sensors. Lodge
rejects identities outside the attested snapshot and durably retains every
valid observation. Only resolved observations enter the ordinary spatial
projection and timeline; an ambiguous detection cannot move an entity merely
because one candidate scored highest.
