# Machine telemetry

Machine telemetry brings live shop-floor data into a project as ordinary tables,
through an ordinary pipeline. A PLC or CNC gateway publishes Sparkplug-style
machine state and telemetry over MQTT or posts it over HTTPS, an MES publishes
JSON events, and Lodge keeps every message. A **Machine telemetry** connector
turns the messages into one typed DataTable per stream, and the connector's live
pipeline maps those rows into `machine`, `work_order`, `inspection`, `part`,
`location`, `operator` and `agent_decision` entities with dated time series,
lifecycle state and relationships. The same path serves a real plant gateway and
a simulator.

```
gateway / MES ──MQTT──▶ plant broker ◀──subscribe── intake worker ─┐
gateway / MES ──HTTPS POST /api/machine-intake/ingest ────────────┤
                                                                   ▼
                        decode and interpret ─▶ raw ledger (committed)
                                                                   │
live pipeline, every window:                                       ▼
  [Machine telemetry] ─ stream tables ─▶ [optional SQL transform] ─▶ [Map into ontology]
                                                                   (entities, time series,
                                                                    state, relationships)
```

Receiving and mapping are separate on purpose. Receiving retains every message
and answers the sender; it writes no table and no entity. The pipeline reads the
ledger from a cursor each live window, so a stopped or paused pipeline loses
nothing: it catches up when it runs again.

## The connector

Create a `machine_telemetry` connector like any other connector (Connections, the
Library, or `create_connector` over the API or MCP). Its config:

```json
{"transport": "https_push",
 "mapping": { "...": "omit to start from GET /api/machine-intake/default-mapping" },
 "max_messages_per_window": 5000}
```

`transport` is `https_push` (a gateway posts to Lodge) or `mqtt` (Lodge subscribes
to the plant broker, configured under `mqtt`, see below). The broker password, when
there is one, is the connector's credential `password`; it is stored encrypted and
never returned. Configuration is validated when it is saved: an unknown key, a
transport without its settings, or a mapping that does not parse is refused.

A connector is only the receive endpoint and its credentials; messages reach
tables and the ontology through its **live pipeline**: the connector step, a
**Map into ontology** step and a stream trigger with a 5 second window. Creating
the connector does not create that pipeline: its page shows how many messages
wait with no pipeline reading them and offers **Create a pipeline for this
connection** (`POST /api/connectors/{connector_id}/pipelines` with a `name`),
which creates exactly this pipeline in the folder you choose. The pipeline is an ordinary automation: open it on the canvas, add
steps, pause it or change its trigger. Messages received before it exists wait in
the ledger and are read from its cursor once it runs.

Each connector has one receive endpoint holding its gateway token, broker
connection state and message counters:

* `GET /api/machine-intake/connectors/{connector_id}/endpoint`: ingest path, token
  prefix and live health (`read:connectors`, project `connector.read`).
* `POST /api/machine-intake/connectors/{connector_id}/token`: issue the gateway
  token. The response carries `token` (`mti_...`) exactly once; only its SHA-256 hash
  is stored, and any previous token stops working at once (`write:connectors`,
  project `asset.write.content`).
* `GET /api/machine-intake/connectors/{connector_id}/rejections`: ignored and
  rejected messages from the last 24 hours with their reason codes.

The same appear in the connector step's inspector on the pipeline canvas, which
also shows the step's live state on its card. The token is separate from the Hive
HMAC device scheme and from user sessions, and it can only post messages for its
own connector. Disconnecting the connector refuses further messages.

## The live pipeline

Every window the connector step reads the messages that arrived since its cursor,
interprets them under the connector's mapping, and appends one row per reading to
the stream's table, named `<connector>: <stream> readings`. Columns: `entity_key`
(the identity the stream's `identity` template renders, such as the machine),
`entity_name`, `observed_at` (device time), `received_at`, `source_message_key`,
and one typed column per mapped field. Tables are append-only: each window's rows are one
append keyed on the window's ledger range, so a window repeated after a crash
adds nothing twice, and the next step reads exactly what the window added. Each table's output preview on the canvas shows its newest rows
and refreshes while the run is live.

A window with nothing to read does not run. When the ledger holds no message
after the connector's cursor, the live run sleeps (its phase reads
`waiting_for_data`) without syncing, and the next accepted or ignored message
wakes it at once. A sleeping run also checks its ledger on its own every five
minutes; that is when it notices a duration limit or a pipeline edit while no
data arrives.

**Map into ontology** applies each upstream table's ontology mapping to the rows
that arrived since it last ran. A new identity becomes an entity; every row adds
dated time-series points; the mapping's state binding moves lifecycle state; its
relationship bindings assert edges, after every table of the window has been
applied, so an edge from one stream to another resolves in the same window. A
table's mapping is created from its stream the first time the table is written
and is then operator-owned: edit it like any other tabular mapping. This step is
the only way live rows reach entities.

While the pipeline runs, it keeps these mappings current itself, so the
scheduled freshness sweep reports them as live and does not queue full rebuilds
of them. A rebuild an operator starts still runs: the step waits for it and
checks again every few seconds, then applies only the rows that are still new.
A step that loses a lock to another writer goes back to pending and runs again
on the next advance; its writes and its read cursor roll back together, so no
row is lost or applied twice, and the live run keeps going.

To transform a stream, create a SQL transform whose input is the stream table
(`create_transform`, kind `sql`), for example:

```sql
SELECT *, speed_m_min / target_speed_m_min * 100 AS speed_pct,
       bearing_temperature_c >= 75 AS bearing_hot
FROM machines
```

Then add a `transform_run` step for it after the connector step, and make Map
into ontology depend on both steps (one `update_pipeline_definition` call). An
edit takes effect at the next window: the running live run finishes the window
it is in, and the stream trigger starts the next run on the new pipeline. Table
and connector cursors carry the position across, so no message is skipped or
read twice.

On a live run a transform reads only the rows its first input gained since it
last ran and appends its result, so each window costs what arrived in it. Its
first run reads the whole input table once. Any further inputs are reference
tables and are read in full. Only SQL transforms run incrementally; a Python
transform on a live pipeline is refused unless its step sets
`incremental: false`, which reprocesses the whole table every window.

To put the new columns on the stream's entities, give the transform's output
table a mapping for just those columns, with the stream mapping's entity type,
identity column (`entity_key`) and `identity_resolution`. Each stream mapping
declares `entity_key` as an entity-unique identifier in the namespace
`machine_telemetry_<entity type>`. A mapping that declares the same claim
attaches its rows to the entities the stream already made; without it, the
output table's rows would make a second set of entities. The stream's own
mapping keeps applying, so the entity carries both the reported and the derived
series.

## Connecting a gateway

### HTTP batch

For gateways that can POST but not publish MQTT:

```bash
curl -sS -X POST "$LODGE/api/machine-intake/ingest" \
  -H "Authorization: Bearer $INTAKE_TOKEN" -H 'Content-Type: application/json' \
  -d '{"messages": [{"topic": "spBv1.0/plant-a/DDATA/cell1/VMC1",
                     "payload": {"timestamp": 1772431200000, "seq": 7,
                                 "metrics": [{"name": "Execution", "value": "RUN"}]}}]}'
```

Or `Content-Type: application/x-ndjson` with one `{"topic", "payload"}` object per
line. This is the twin's `--events-jsonl` format unchanged, so a recorded run
replays with `split -l 1000 run.jsonl chunk_` and one POST per chunk.

Limits: 1000 messages and 4 MiB per request. Use `payload_b64` instead of
`payload` to retain exact bytes or send a non-JSON body. The response lists each
message as `accepted`, `duplicate`, `ignored` (valid, but no stream maps it) or
`rejected` (with a `code`). A `503` with `Retry-After` means the batch could not be
stored; send it again.

### MQTT subscription

Lodge connects out to the plant's broker. Set the connector's config to the `mqtt`
transport, and the broker password as its credential:

```json
{"transport": "mqtt",
 "mqtt": {"host": "broker.plant.example", "port": 8883, "tls": true,
          "username": "lodge", "topic_filters": []}}
```

The worker subscribes to the filters the mapping implies (`spBv1.0/#` for
Sparkplug streams and each JSON selector's topic) plus any `topic_filters`, at
QoS 1 with a persistent session, so the broker queues messages while the worker
is away. A message is acknowledged to the broker only after its batch is in the
ledger, and a batch that cannot be stored is never acknowledged.

Broker requirements:

* Give the Lodge user read access to the Sparkplug namespace and MES topics only.
* Allow enough unacknowledged messages. The worker acknowledges per batch, so a
  broker `max_inflight_messages` of 20 limits throughput to roughly 10 messages a
  second. Use 0 (unlimited) or at least the batch size (`LODGE_MACHINE_INTAKE_FLUSH_MESSAGES`,
  default 500).
* Hosts must resolve to public addresses. A broker on a plant LAN or VPN must be
  listed by the operator in `LODGE_MACHINE_INTAKE_PRIVATE_BROKER_HOSTS`
  (comma-separated exact hostnames or IPs). Tenants cannot widen this. The
  connector's connection check reports a refused host.
* The name is resolved again immediately before every connect and reconnect, every
  returned address must be public (or the host must be listed), and the worker dials
  the checked IP rather than the name, so a hostname that changes its answer after
  the connector was saved cannot steer the connection, or the broker login sent over
  it, to an internal service. TLS still verifies the certificate against the configured
  hostname. The connected peer is checked once more after the broker answers.
* A connector that sets an MQTT username or password must use `tls: true`, unless the
  operator listed the broker above. Credentials never cross the network in plaintext
  by tenant choice; saving such a config is refused.

The worker is the `machine-intake` service (`python -m backend.workers.machine_intake`).
It reads the connector table on a short interval, so adding, editing, disconnecting
or removing a broker connection needs no restart. A Postgres advisory lock per
endpoint keeps two replicas from holding the same client id. It exposes Prometheus
metrics on `LODGE_MACHINE_INTAKE_METRICS_PORT` (9195):
`lodge_machine_intake_messages_total{outcome}`, `lodge_machine_intake_rows_total`,
`lodge_machine_intake_batch_seconds`, `lodge_machine_intake_batch_failures_total{stage}`,
`lodge_machine_intake_queue_depth`, `lodge_machine_intake_connections{state}`.

## Message formats

**Machine state and telemetry** use the Sparkplug namespace
`spBv1.0/<group>/<DBIRTH|DDATA|DDEATH>/<edge node>/<device>` with a JSON body:

```json
{"timestamp": 1772431200000, "seq": 7,
 "metrics": [{"name": "Execution", "dataType": "String", "value": "RUN"},
             {"name": "Spindle/LoadPct", "dataType": "Double", "value": 61.5}]}
```

`timestamp` (epoch milliseconds) is the device time and is required. Real Sparkplug
B is protobuf. Only the JSON body is decoded today. A protobuf body is retained
and rejected as `unsupported_payload_encoding`, so a plant that switches encodings
sees a counted, named error instead of silent loss. Configure the gateway to publish the documented JSON encoding.

**MES events** are JSON objects on any topic a selector matches, conventionally
`<enterprise>/<site>/<area>/mes/<event type>`, carrying `eventId`, `eventType` and
`timestampMs` (epoch milliseconds) or `timestamp` (ISO 8601).

## Interpretation: the mapping

A connector's `mapping` lists **streams**. Each stream selects messages, names the
entity type they describe, derives identity, and lists fields:

| Key | Meaning |
| --- | --- |
| `selectors` | `sparkplug` (with `verbs`) or `json` (a topic filter with `+`/`#` and optional `event_types`). A message may feed several streams. |
| `entity_type`, `identity` | One stream per entity type. `identity` is a template over message tokens, for example `{device}` or `{unit}#{attempt}`. |
| `fields` | `column`, ordered `sources` (`metric:<name>`, `json:<dotted.path>`, `ctx:<token>`), `type` (`number`, `string`, `boolean`), `shadow`, and optional `verb_values`. First present source wins. Every field is a time series; the entity shows the shadow value (latest by default). |
| `state` | Drives the entity's lifecycle from one field. A value not in `map` leaves the state alone. |
| `relationships` | An edge from this entity to the entity named by a field. The target is found by identity in `target_stream`, then in each of `fallback_streams` in order, so one field can name a machine or a plain location. |
| `extra_identities` | More identity templates. Each one that renders gets its own row from the same message, so one message can touch several entities of one type. |
| `defer_identity_to` | Streams whose identities win: a row whose identity already exists as an entity of one of them, or arrives for one of them in the same window, is not written. This keeps one place from existing as two entities. |
| `allowed_groups` | Sparkplug groups this connector may receive. Others are rejected as `group_not_allowed`. |

`GET /api/machine-intake/default-mapping` returns the starting document:

| Stream (entity type) | Fed by | Properties and state | Edges |
| --- | --- | --- | --- |
| `machines` (`machine`) | Sparkplug state and telemetry; `production.*`, `machine.*`, `maintenance.*`, `cobot.action` | `Execution`, `Spindle/LoadPct`, `Spindle/RPM`, `Tool/*`, `Power/kW`, `Part/Count`, current work order and part, last event, and for a robot's action: `last_action`, `served_machine`, `action_from`, `action_to`, `action_seconds`. State: `running`, `idle`, `setup`, `down`, `offline` | `worked_on` work order, `served_machine` machine, `handled_part` part |
| `work_orders` (`work_order`) | `work_order.*` | quantity, due, priority, outcome counts. State: `planned`, `released`, `material_ready`, `in_progress`, `completed` | `assigned_to` machine |
| `inspections` (`inspection`) | `quality.inspection_result` | result, feature, deviation. State: `passed`, `failed` | `inspects` work order, `measured_on` and `produced_on` machine |
| `parts` (`part`) | `material.part_moved` | `work_order`, `part_family`, `location`, `previous_location` (each a time series, so a part's route and work in progress by station are queries) | `part_of_work_order`, `moved_to_station`, `moved_from_station` (a machine, or a location when the place is not a machine) |
| `locations` (`location`) | `material.part_moved` (origin and destination) | last part moved there or from there, and its work order. Only places that are not machines: racks, staging, a dock, a supplier | none |
| `operators` (`operator`) | `operator.assigned`, `operator.released` | station, activity. State: `working`, `available` | `works_at` machine |
| `agent_decisions` (`agent_decision`) | `agent.action` | actor, action, `outcome`, target work order, machine and queue, full `arguments`, result message, rationale. State: `applied`, `refused` | `concerns_work_order`, `concerns_machine` |

Copy it, edit metric and event names to match the plant, and send it as `mapping`.
Notes on the newer streams:

* A part carries its current place as the `location` property and its previous one as
  `previous_location`. The `moved_to_station` and `moved_from_station` edges accumulate, so they
  describe every place the part has been, not only the current one.
* A station that is a machine is the machine entity, never also a location. The `locations`
  stream proposes both ends of every move and defers to `machines`: a row is written only when no
  machine has that identity. Machines are known from their Sparkplug birth, so a place that is a
  machine is dropped. A move to a machine id before that machine has reported anything would
  create a location for it, so connect Sparkplug devices before MES events.
* A robot's actions are not entities. Each `cobot.action` writes a row on the robot's own
  `machine` entity (`last_action`, `served_machine`, `current_part`, `action_from`, `action_to`,
  `action_seconds`), so the action history is the history of those time series, at no entity cost
  per action. The `served_machine` and `handled_part` edges come from the machines stream.
* `agent_decisions` creates one entity per decision (identity is the event id). Decisions are
  low-frequency, auditable records. Plan entity volume from the decision rate.
* The relationship type for a multi-target edge records the first target stream's entity type
  (`machine` for `moved_to_station`). The edge itself may point at a `location`.
* `outcome` on a decision is the reported result (`true` applied, `false` refused). There is no
  confidence number. The rationale is the sender's text as sent.
* Relationship type names are unique per project (`served_machine`, `concerns_work_order`, and so
  on), because a relationship type is created once from the first stream that asserts it.

A stream's entity type, state and relationships seed its table's ontology mapping
the first time the table is written; after that the mapping is operator-owned
(see Changing a connector's mapping). Rows reach entities only through the
pipeline's Map into ontology step, which applies the table's mapping through the
shared observation path the Hive sensors use, so branch scope, provenance,
lineage and tenant row security apply.

A metric that a message omits reads as a null point at that timestamp. Aggregations
ignore nulls, and each field's shadow shows the most recent reported value.

## Rate limits and volume quota

Every connector is held to deployment-wide ceilings, over HTTP and MQTT alike:
`LODGE_MACHINE_INTAKE_MESSAGES_PER_MINUTE` (default 60000) and
`LODGE_MACHINE_INTAKE_DAILY_BYTES` (default 5 GiB per UTC day). Counters live in Redis
and are charged per batch; a refused batch is not charged, retained or counted. Over
HTTP the answer is `429` with `Retry-After` and the reason. On MQTT the worker holds
the batch unacknowledged, pauses, and retries, so the broker keeps the backlog. In both
cases the connector's health shows `throttled` with the ceiling that was hit. Tenants
cannot raise the ceilings. If Redis is unavailable the limiter admits traffic.

## Retention, deduplication and reason codes

Every received payload is stored in `machine_raw_envelopes`: exact bytes (zlib-compressed
at rest; the SHA-256 and size describe the original and are verified on read), topic,
transport, receive time, device time, SHA-256, and the outcome. Rows cannot be
updated (a database trigger refuses it). The message key is
`sp/<group>/<node>/<device>/<verb>/<timestamp>/<seq>` for Sparkplug, `ev/<eventId>`
for events, and a content hash otherwise.

* Identical bytes under a used key are a **duplicate**: nothing changes.
* Different bytes under a used key are a **conflict**: the original is untouched,
  the newcomer is kept under a `#conflict:` key as `message_key_conflict`, and it
  is never applied.
* Payloads over 4 MiB cannot be retained and are refused as
  `payload_exceeds_retention_limit` (logged with topic and size).

| Outcome | Codes |
| --- | --- |
| `ignored` | `no_matching_stream`, `no_mapped_values`, `sparkplug_host_state` |
| `rejected` | `payload_not_json`, `payload_not_object`, `payload_too_deep`, `unsupported_payload_encoding`, `invalid_sparkplug_payload`, `topic_unrecognized`, `payload_too_large`, `missing_timestamp`, `invalid_timestamp`, `missing_identity`, `group_not_allowed`, `message_key_conflict`, `payload_exceeds_retention_limit` |

Ignored messages stay in the ledger, and each live window reads them again under the
connector's current mapping, so a stream added later picks them up once the connector's
cursor is cleared (see below). Rejected messages could not be read and are never applied.

### Changing a connector's mapping

The connector's mapping says how messages become rows, and it can change at any
time: new messages use it from the next window. A new stream gets a new table
and mapping on its first row. A new field on an existing stream becomes a new
column of that stream's table; the table's ontology mapping is operator-owned
and is not rewritten, so add the column to the mapping (for example as a time
series) to map it.

To apply a changed mapping to messages already received, clear the connector's
cursor (the `messages` row of `connector_stream_states` for the connector). The
next window reads the ledger from the beginning under the new mapping. Each
stream table remembers the last message it was given (its `stream:<name>` row),
so a stream gets only messages it has not seen: a new stream receives the full
history and the others receive nothing twice.

## Health

`GET /api/machine-intake/connectors/{connector_id}/endpoint` reports `health.status`:

| Status | Meaning |
| --- | --- |
| `healthy` | Receiving messages. |
| `waiting` | No messages yet. |
| `quiet` | No message for ten minutes. |
| `stalled` | An MQTT connector whose worker has not reported for 90 seconds. |
| `disconnected` | The worker is up but the broker connection is not. |
| `throttled` | The connector hit a rate or daily volume ceiling; `detail` says which. |
| `failing` | The last batch could not be stored; `last_error` says why. |

It also returns message counters (received, accepted, duplicate, ignored,
rejected), rejection counts by code, and connection timestamps. The live
pipeline's connector step reports the same health, and what its last window
read, on its canvas card.

## Connecting the machining-cell twin

The twin already publishes the Sparkplug and MES messages above.

1. Create a Machine telemetry connector (the default mapping matches the twin's
   metrics and events) and issue its gateway token.
2. Either run the twin with `--mqtt-host <broker>` and use the `mqtt` transport
   (add the broker host to `LODGE_MACHINE_INTAKE_PRIVATE_BROKER_HOSTS` if it is on a
   private network), or POST its `--events-jsonl` output as NDJSON with the token.
3. Run with `--anchor-now` for live timestamps.

## Connectors created before the pipeline

migration 0664 turned every machine intake source into a Machine telemetry
connector: same endpoint, same token hash, same MQTT client id, same stream
tables and mappings, so gateways keep delivering unchanged. Those tables keep
their columns (they have no `received_at`), so no reader has to re-read them. Each connector's
cursor starts after the last message already applied. Run
`python -m backend.workers.machine_intake adopt` once afterwards: it creates the
live pipeline for every Machine telemetry connector that is in no pipeline,
leaves any connector that already is alone, reports a connector it could not
adopt without stopping the rest, and is safe to run again.

## Limits to plan for

* Each live window is one connector sync job and one mapping pass. A new identity
  (a new work order, a new inspection) triggers a materialization of that table's
  mapping; rows for known identities only append time-series points. This suits
  job-shop event rates. A plant publishing thousands of new entities a minute needs
  larger windows (`max_messages_per_window`, the trigger's `window_delay_seconds`).
* The raw ledger stores compressed payload bytes in Postgres, one row per message, and
  nothing expires them yet. Plan database growth from the message rate and the
  daily volume quota, and expect retention tiering to be needed at plant-wide rates.
* A relationship whose target entity does not exist yet is counted and asserted
  the next time a row names it.
