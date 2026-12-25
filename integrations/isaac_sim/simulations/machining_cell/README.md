# Machining cell digital twin (phase 1)

A live digital twin of a precision CNC machining cell, built in NVIDIA Isaac Sim 6 and driven by a
discrete-event model of the shop's work. Work orders cause everything that moves. Every state change
leaves the twin as the telemetry and MES messages a real plant would publish, so Lodge can ingest it
the way it would ingest the real shop.

The cell: a band saw, a 5-axis vertical machining center tended by a UR10e cobot, a second vertical
machining center, a CNC lathe, a CMM, a deburr bench, a pack bench, racks, carts and trays, and two
or three operators by shift. Parts are hydraulic manifold blocks, mounting brackets, turned shafts and
valve bodies.

## Proof (run on the RTX 5090 box)

Evidence file: `proof/demo-evidence.jsonl` (6963 scene-versus-model checks, 0 mismatches, door
readbacks from the USD stage, cobot TCP readbacks).

* `blender/build_all.sh`: every generator passes the floating-part audit (0 floaters), every USD
  passes the material fix with 0 dangling bindings.
* Smoke run: 304 frames, 2063 checks, 0 mismatches, non-black frames.
* Demo scenario in Isaac (RTX real-time, 1920x1080, 1081 frames, a 36 s clip at 30 fps): a VMC2
  breakdown, the dispatcher expediting WO-2102, the cobot then loading WO-2102 parts instead of the
  earlier-due WO-2101 batch, and a CMM failure that sends WO-2101-002 back for rework. Clip on the box:
  `~/lodge-film-work/machining-cell/out/demo.mp4`.
* Four simulated hours of the week scenario through the Isaac scene with no rendering: 1200 frames,
  8282 checks, 0 mismatches.
* Stills in `proof/`: `cell_overview.jpg`, `cell_wide.jpg`, `vmc2_breakdown.jpg`,
  `robot_unload_load_after_expedite.jpg`, `cmm_inspection_fail.jpg`, `lathe.jpg`.

## The look

* The cell is laid out as a job shop: the machine row stands against the back wall under a cable tray
  and air line, the cobot sits inside yellow guarding with a light curtain across its opening, the
  finishing benches and shipping stand on the east wing and raw stock at the west end, so no bench
  blocks a machine from the front.
* Machines carry sheet-metal seams and bolt rows, recessed panels, hazard strips at the foot, dirt
  and coolant film, oil streaks, chip conveyor and bin, coolant tank, bellows way cover, mist
  collector, cable tray and conduit. The shell has steel columns, trusses, skylights, high-bay lights,
  west-wall windows, signs with generic words only, air line, panels and SimReady dressing.
* Operators use plant-twin's retargeter with heading-only alignment: the default spine alignment
  leaned walkers over into a half-fall.
* Overlay: `--hud full|minimal|off`. Panels use the landing's dark tokens (paper, ink, ink-2, hairline).
  The webfonts (Archivo, Azeret Mono) are not on the box, so Liberation Sans and Liberation Mono stand
  in. Event lines fade after nine seconds of video.

Known visual limits: window glass is a rough, almost clear surface because OmniGlass and a smooth
preview surface both rendered the panes as black mirrors in real time, the floor is procedural rather
than scanned, and stains and wear are painted into one floor texture.

## What is here

| Path | What it is |
| --- | --- |
| `cellsim/` | The factory model. Pure Python, no Isaac. Deterministic from a seed. |
| `cellsim/engine.py`, `flow.py` | Machines, operators, breakdowns, tool wear, work-order routing, inspection, rework, scrap. |
| `cellsim/control.py` | The control API an agent calls: expedite, resequence, move a job, schedule maintenance. |
| `cellsim/events.py` | Event record and the wire shapes: Sparkplug-style DDATA for machines, JSON MES events. |
| `cellsim/http_sink.py` | Publishes the same messages to Lodge's machine telemetry intake over HTTPS. |
| `cellsim/policy.py` | A forecasting dispatcher that stands in for the Lodge agent. |
| `cellsim/demo.py` | The proof scenario: compressed shift with a breakdown, an inspection failure and an agent action. |
| `scene/state.py` | What the scene shows, derived only from events. Pure Python. |
| `scene/layout.py`, `slots.py`, `director.py`, `hud.py`, `evidence.py` | Placement, part slots, camera direction and speed, overlay text, evidence log. Pure Python. |
| `scene/usd_build.py`, `usd_util.py`, `apply.py`, `robot.py`, `people.py`, `frames.py` | The Isaac side: stage, rigs, cobot kinematics, operators, capture. |
| `blender/` | Parametric generators for the machines, CMM, saw, racks, carts, benches and parts. Audited for floating parts. |
| `run_cell.py` | The one entry point. |
| `dims.py` | Dimensions shared by the Blender generators and the scene. |
| `tests/` | pytest suite for the model, the wire format, the scene logic and the USD plumbing. |

## Run it

Model only, no Isaac. A week of events as the messages a plant would send:

```bash
python run_cell.py --model-only --scenario week --hours 120 --events-jsonl week.jsonl
```

Tests (the model and wire tests need only pytest and Pillow, the USD scene tests also use `usd-core`,
and the intake contract test imports `backend.modules.machine_intake`, which needs `pydantic`):

```bash
uv run --no-project --with pytest --with pillow --with usd-core --with numpy --with pydantic \
    python -m pytest tests -q
```

On the render box. `tools/box.sh` drives it (sync, build, smoke, demo, clip, pull). The repo layout is
replicated there because the scene reuses the plant-twin pipeline (maintained privately: Isaac
helpers, IK, character retargeting, the USD material fix):

```bash
tools/box.sh sync && tools/box.sh build     # Blender 5.0.1 generators, floating-part audit, USD, material fix
tools/box.sh smoke                          # Isaac headless smoke run with scene-versus-model checks
tools/box.sh demo && tools/box.sh clip      # the proof capture and an mp4
tools/box.sh pull out                       # events, evidence, frames, clip
```

`--speed adaptive` (default) plays routine stretches fast and slows around events. `--speed 1` is
plain real time against the wall clock, windowed or headless. `--render-mode RealTimePathTracing`
switches to the RTX Real-Time 2.0 renderer. Classic path tracing is not used: it returns black frames
on this install.

## The event stream

Every event goes out as a message. `run_cell.py --events-jsonl` writes one line per message
(`{"topic", "t", "payload"}`), `--mqtt-host` publishes the same messages to a broker at QoS 1, and
`--intake-url` POSTs them to Lodge (see Connecting to Lodge). Sparkplug topics are
`spBv1.0/larkspur-precision/<DBIRTH|DDATA|DDEATH>/cell1/<machine>` and MES topics are
`larkspur-precision/plant1/cell1/mes/<event type>`, the shapes the intake's default mapping reads.

Machine state and telemetry are Sparkplug-style. Topic `spBv1.0/larkspur-precision/<verb>/cell1/<device>`
where verb is `DBIRTH` when the run starts, `DDATA` for changes and samples, `DDEATH` when it stops.
Payload is `{"timestamp": ms, "seq": 0..255, "metrics": [{"name", "timestamp", "dataType", "value"}]}`.
Real Sparkplug B is protobuf. The namespace, lifecycle and metric typing follow the specification and
the body is JSON so any consumer can read it.

| Metric | Meaning |
| --- | --- |
| `Execution` | `RUN`, `IDLE`, `SETUP`, `DOWN` |
| `Execution/Reason` | `cycle`, `loading`, `unloading`, `changeover`, `tool_change`, `waiting_operator`, `no_work`, `breakdown`, `planned_maintenance` |
| `Job/WorkOrder`, `Job/Part`, `Operator` | what the machine is working on and who is with it |
| `Spindle/LoadPct`, `Spindle/RPM`, `Tool/Number`, `Tool/WearPct`, `Power/kW`, `Part/Count` | sampled every `telemetry_period_s` |

Devices are `SAW1`, `VMC1`, `VMC2`, `LATHE1`, `DEBURR1`, `CMM1`, `PACK1` and `COBOT1`.

MES events are JSON on `larkspur-precision/plant1/cell1/mes/<event_type>` with `eventId`, `eventType`,
`timestamp` (ISO, UTC) and `timestampMs`:

| `eventType` | Payload fields beyond the envelope |
| --- | --- |
| `work_order.released` / `material_received` / `started` | `wo`, `family`, `qty`, `due`, `customer`, `part_no`, `priority` / `delayed_s` / `machine` |
| `work_order.operation_completed` | `wo`, `op`, `op_idx`, `kind` (normal, rework, remake), `units` |
| `work_order.completed` / `late` / `priority_changed` | `shipped`, `scrapped`, `reworked`, `on_time`, `lateness_s` / `remaining` / `priority` |
| `production.cycle_started` / `cycle_completed` | `wo`, `unit`, `op`, `cycle_s`, `part_count` |
| `production.setup_started` / `setup_completed` | `wo`, `from_setup`, `to_setup`, `duration_s` |
| `quality.inspection_result` | `unit`, `attempt`, `result` (PASS, FAIL), `disposition` (accept, rework, scrap), `feature`, `nominal_mm`, `measured_mm`, `deviation_mm`, `tolerance_mm`, `origin_machine`, `tool_wear_pct` |
| `machine.breakdown` / `repaired` / `tool_changed` | `cause`, `expected_repair_s` / `downtime_s` / `tool_no`, `wear_pct_before` |
| `maintenance.scheduled` / `started` / `completed` | `start`, `duration_s` |
| `material.part_moved` | `unit`, `wo`, `family`, `source`, `to` |
| `cobot.action` | `action` (load, unload), `machine`, `unit`, `source`, `to`, `duration_s` |
| `operator.assigned` / `released` | `operator`, `activity` |
| `agent.action` | `actor`, `action`, `args`, `ok`, `message`, `reason` |

## Connecting to Lodge

Lodge's Machine telemetry connector (`docs/machine-telemetry-intake.md`) takes exactly these messages.
`backend/modules/machine_intake/profiles.py` holds the default mapping, and
`tests/test_machine_intake_contract.py` runs the twin's demo through the intake's own envelope
parser, decoder and interpreter, so the twin and the intake cannot drift apart. Machines, work orders
and inspections become entities with time series and lifecycle state, linked by `worked_on`,
`assigned_to`, `inspects`, `measured_on` and `produced_on`.

1. Create a Machine telemetry connector and issue its gateway token. Creating the connector also
   creates its live pipeline (connector step, Map into ontology, stream trigger). The token is
   returned once; only its hash is stored:

   ```bash
   CONNECTOR_ID=$(curl -sS -X POST "$LODGE_URL/api/connectors" \
     -H "Authorization: Bearer $LODGE_USER_TOKEN" -H 'Content-Type: application/json' \
     -d '{"project_id": "'$PROJECT_ID'", "connector_type": "machine_telemetry",
          "display_name": "Machining cell twin", "config": {}, "credentials": {}}' | jq -r .id)
   curl -sS -X POST "$LODGE_URL/api/machine-intake/connectors/$CONNECTOR_ID/token" \
     -H "Authorization: Bearer $LODGE_USER_TOKEN"
   ```

   Keep the `mti_...` token in your shell or secret store. Do not commit it.

2. Run the twin in one of two modes, both with `--anchor-now` so timestamps are current.

   HTTP, for any machine that can reach Lodge over HTTPS. The twin batches at most 1000 messages and
   4 MiB per request and waits out `429` and `503` answers using `Retry-After`:

   ```bash
   export LODGE_INTAKE_URL=https://your-lodge.example
   export LODGE_INTAKE_TOKEN=mti_...
   python run_cell.py --model-only --scenario week --hours 120 --anchor-now
   ```

   MQTT, through the plant's broker. Set the connector to the `mqtt` transport with an `mqtt` block
   (see the machine telemetry doc, and list a private broker host in
   `LODGE_MACHINE_INTAKE_PRIVATE_BROKER_HOSTS`), then publish to it:

   ```bash
   python run_cell.py --model-only --scenario week --hours 120 --anchor-now --mqtt-host broker.plant.example
   ```

3. Open the connector's live pipeline on the canvas, or watch
   `GET /api/machine-intake/connectors/$CONNECTOR_ID/endpoint` for `healthy` and the accepted counts. A recorded
   `--events-jsonl` file replays as NDJSON in 1000 line chunks (`split -l 1000`).

Every event family the twin publishes is mapped by the default profile, so none reports as `ignored`:

| Event | Becomes |
| --- | --- |
| `material.part_moved` | `part` (current and previous location as time series, linked to its work order and to each station it moved to or from) and a `location` for every place that is not a machine. A machine station is the machine entity, never also a location |
| `cobot.action` | time series on the robot's own `machine` entity (action, machine served, part, from, to, duration), with `served_machine` and `handled_part` edges. No entity per action |
| `operator.assigned` / `operator.released` | `operator` (`working` / `available`, with the station and activity) linked to the station |
| `agent.action` | an `agent_decision` (actor, action, outcome `applied` or `refused`, targets, arguments, rationale) linked to the work order and machine it concerns |

A connector created before these streams existed keeps its mapping. See "Changing a connector's
mapping" in `docs/machine-telemetry-intake.md` to add them and re-read the retained messages.

## The agent loop

`cellsim/control.py` is the control surface: `expedite(wo)`, `resequence(queue, [wo...])`,
`move_job(wo, machine)`, `schedule_maintenance(machine, start, duration)`. Each returns a result,
refuses bad requests without changing the cell, and emits an `agent.action` event.

`cellsim/policy.py` is a stand-in agent. Every minute of simulated time it copies the cell, plays the
copy forward under a different random seed (it cannot see the faults the real cell is about to have),
and expedites the order whose expedite cuts forecast total tardiness the most. In the proof scenario
that one decision changes which part the cobot loads next, and tests assert it
(`tests/test_demo.py`). The forecast is an expectation, not a promise: it can be wrong, and a test
documents a case where it is.

## Honest boundary

Simulated, not calibrated:

* Cycle times, setup times, MTBF, MTTR, tool life and inspection failure rates are plausible
  assumptions for a job shop (`cellsim/catalog.py`). None is measured from a real machine. Inspection
  failure probability rises with tool wear by an assumed quadratic law.
* Operators have shifts (06:00 to 14:30 two operators, 14:30 to 23:00 one, nights and weekends none)
  and take part in setups, loading, deburring, packing. Walking, breaks and skill differences are not
  modeled. Parts move between stations instantly in the model.
* The cobot's motion comes from inverse kinematics and the plant's own load and unload durations. It
  is kinematic: no physics, no gripper force, no collision checking beyond choosing waypoints that
  clear the doors by construction.
* Operators and parts move by animation only. Parts hop or pop between nearby stations rather than
  being carried, and a full tray hides parts (the overlay still counts them).
* The Blender machines are generic and brand-free. Their dimensions are plausible, not copied from a
  product. Cutting is shown as spindle, table, probe and chuck motion, not material removal.
* The proof clip runs at compressed cycle times (a quarter of real) with adaptive time lapse. The
  overlay shows the time factor. The multi-hour runs use real times.
* The breakdown and the failed inspection in the proof are injected faults so that they land in the
  window. The expedite is the dispatcher's own decision.

Calibrated: nothing yet. Phase 2 replaces assumptions with the shop's own machine data.

## Phase 2

1. Run the twin against a live project through the intake with a real operator watching the
   ontology, and add mapped streams for the agent, cobot and material events.
2. Close the agent loop: replace `LookaheadPolicy.step` with a call into a Lodge agent that reads the
   ontology and calls the control API, so the agent is proven against the twin before it touches the
   real shop.
3. Stream into a Lodge app: serve the rendered view and the event feed into an App Workspace.
4. Calibrate from the real shop's machine data and MES history, and replace the stochastic
   assumptions with fitted distributions.
5. Model walking, carts and forklifts, and use the twin to design layout changes before they are made
   on the floor.
