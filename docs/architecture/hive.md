# Hive sensor mesh

Hive turns edge observations into operational ontology objects, temporal
evidence and governed state changes. Edge devices publish over MQTT; the Lodge
bridge validates and normalizes each payload, while an approved tabular
ontology mapping controls entity identity, properties, time series, spatial
placement and lifecycle state. The originating sensor, place and capture time
remain source evidence.

Adapters seed a default mapping only when a feed is first created. After that,
the approved mapping is operator-owned: ingestion does not rewrite a newer
mapping from code defaults. Publishing a mapping version can therefore change
identity columns, state-value mappings or spatial columns without changing the
MQTT bridge. Mapping approval rejects columns that are not present, partial
pose definitions, quaternion definitions missing any component and lifecycle
states not declared on the target entity type.

Camera observations keep source identity separate from resolved ontology
identity. Every tracklet must carry a non-empty `local_id`; the durable source
key is observer, local tracklet and capture time, while `entity_key` records the
resolver's conclusion. This preserves two tracklets even when they resolve to
the same object. Each row also retains the resolver's reason and whether it
created a new identity. Delayed messages remain historical evidence but cannot
rewind the resolver's latest belief or distort the next motion decision. The
apparent pixel extent used by motion resolution is retained and restored after
a bridge restart. Source tracklets whose latest reports remain inside the
continuity window when the bridge restarts are also restored to their persisted
ontology identities. This prevents nearby same-class objects from silently
swapping identities merely because the bridge process restarted; stale
tracklets are not restored and require a new decision. If an appearance judge
matches multiple existing objects, Lodge keeps the observation separate instead
of choosing one by iteration order and creating an invisible false merge.

An incorrect resolver conclusion is repaired through the same persisted
observation table, not by deleting sensor evidence or editing entity geometry.
The correction names an exact source-key cohort, asserts its current ontology
identity and row count, supplies the corrected identity and records a reason.
Lodge refuses a stale or over-broad assertion, commits the corrected rows as a
new immutable DataTable transaction, rematerializes the active mapping, and
reapplies its spatial and lifecycle bindings. The prior transaction and signed
raw envelope remain readable. Reversing the asserted identities creates a new
audited transaction and restores the same rigid entity UUIDs. A spatial source
claim moves with the correction: its old derived placement becomes
`superseded`, while rollback reactivates the original claim rather than
creating another copy. Feeds whose ontology identity is itself part of the
source row key cannot use reassignment, because changing that value would
create a second source observation rather than correct the resolver's separate
conclusion; Lodge rejects that shape instead of duplicating evidence.

Identity reassignment is available as the worker-backed
`observation_identity_correction` operation adapter. The operation type remains
normal ontology configuration: its target type, parameter schema, approval
policy and allowed source states are authored in Ontology Studio. A run targets
the entity that currently owns the asserted identity and carries
`datatable_id`, `mapping_id`, `source_match`, `expected_current_identity`,
`corrected_identity`, `expected_row_count` and `reason` as parameters. The
run must cite that exact DataTable in `source_refs`; the adapter refuses a
target that is not the mapping's current accepted entity for that identity.
Agents use the existing `propose_ontology_operation` and
`control_ontology_operation` tools to cite evidence, propose, approve, execute,
inspect or cancel the run; there is no correction-only agent tool or pipeline
requirement. Execution uses the shared durable operation worker. Progress is
persisted during rematerialization, and a cancellation observed before the
terminal commit rolls back the replacement table head, entity projection,
spatial claims and lifecycle bindings together.

## Message authentication

Every camera and Bluetooth message is authenticated with HMAC-SHA256. The
bridge rejects unsigned, modified and excessively future-dated payloads before
parsing their observations. Authenticated older messages are accepted as
historical evidence because they may have waited in a durable offline queue;
source identity makes replay idempotent. Use separate keys so one compromised
sensor class does not authorize another:

```bash
umask 077
openssl rand -hex -out /path/to/hive-camera-signing.key 32
openssl rand -hex -out /path/to/hive-ble-signing.key 32
chmod 600 /path/to/hive-camera-signing.key /path/to/hive-ble-signing.key
```

Copy only the applicable key to each edge host over a secure channel. Key files
must contain at least 32 bytes and must not be accessible by group or other
users. Keep sensor and bridge clocks synchronized; the default future-skew
limit is 60 seconds.

Start a camera observer with its key:

```bash
uv run --with opencv-python --with paho-mqtt --with ultralytics \
  services/edge/hive_observer.py \
  --observer kitchen-camera \
  --camera 0 \
  --place kitchen \
  --signing-key-file /path/to/hive-camera-signing.key
```

The camera publishes a signed report at least every five seconds even when it
detects no objects. Change that bound with `--heartbeat-seconds`. An empty
`tracklets` array is positive evidence that the observer completed a frame and
saw no configured class; no report remains unknown and must not be interpreted
as an empty room.

## Bluetooth presence

Bluetooth ingestion is allowlist-only at two boundaries:

1. The edge scanner maps a local CoreBluetooth UUID or Linux MAC address to a
   chosen Lodge `device_key` and never publishes other discovered devices.
2. The bridge accepts only aliases repeated with `--ble-device-key`.

## Spatial calibration

Hive object and sensor feeds integrate with the Spatial world view without
writing coordinates into entity properties. A calibrated observation payload
may identify a room with `spatial_frame_entity_id`, provide each tracklet's
metric `position_m: [x, y, z]`, and provide the observer's own metric
`sensor_position_m: [x, y, z]`. Lodge resolves the feed identity to its normal
ontology entity, then records a time-indexed, provenance-backed placement in
the ready site model for that room.

The source row remains the identity of the spatial claim. Reports from two
observers at the same event time coexist even when they resolve to the same
ontology entity. Lodge selects the current pose by review state and confidence
without discarding either report, and immutable world snapshots record the
winning claim's provenance for downstream tasks.

A tracklet may also provide metric `dimensions_m: [width, depth, height]`.
Those values are governed by the active observation mapping and create the
entity's immutable box geometry in the selected site-model version. They are
not copied into arbitrary entity properties. All three dimensions must be
finite and positive; malformed or partial dimensions are discarded at the
untrusted message boundary. A later, more accurate mesh or size belongs in a
new site-model version because geometry bindings are immutable within a
version.

Pixel centres and normalized bounding-box coordinates remain observation
evidence. They cannot be promoted to a room pose without an explicit camera or
sensor calibration. A row with no pose remains valid observation evidence. A
row that claims only part of a pose, supplies an invalid value or names a frame
without a ready site model fails the batch rather than silently asserting an
incomplete physical state.

The spatial frame may itself be another placed entity. For example, a cup
observation relative to a refrigerator produces a persistent
`cup → refrigerator → room` frame path. When the camera can no longer see the
cup, replay and snapshots continue to resolve that last governed observation;
silence does not manufacture an absence.

The raw Bluetooth identifier remains in the scanner's local JSON file. Do not
commit that file. A match emits `present` immediately with RSSI evidence. A
device becomes `absent` only after three consecutive completed misses. A
single miss produces no device-state observation because intermittent BLE
advertisements make one negative scan inconclusive. The scanner heartbeat is
still retained. No message means unknown, not absent.

Discover nearby advertisements for allowlist setup. This prints one scan to
the terminal and does not publish or persist it:

```bash
uv run --with bleak services/edge/hive_ble_observer.py --discover --scan-seconds 8
```

Create a local file outside the repository:

```json
{
  "devices": [
    {
      "identifier": "11111111-2222-3333-4444-555555555555",
      "device_key": "my-phone",
      "label": "Mark's phone"
    }
  ]
}
```

CoreBluetooth UUIDs are local to the scanner host. Run discovery separately on
each Mac. Some devices rotate their advertised identity or stop advertising;
prove repeatability across several scans before allowlisting them.

Start the edge observer:

```bash
uv run --with bleak --with paho-mqtt services/edge/hive_ble_observer.py \
  --observer bedroom-ble \
  --place bedroom \
  --allowlist /path/to/ble-devices.json \
  --signing-key-file /path/to/hive-ble-signing.key \
  --misses-before-absent 3
```

Start the Lodge bridge with the same public aliases, never the raw identifiers:

```bash
python -m backend.scripts.integrations.hive_observer_bridge \
  --project-id <project-uuid> \
  --actor-email <your-email> \
  --camera-signing-key-file /path/to/hive-camera-signing.key \
  --ble-device-key my-phone \
  --ble-signing-key-file /path/to/hive-ble-signing.key
```

The bridge writes as the person in `--actor-email`, who needs edit access to the
project.

Each allowlisted device becomes a `hive_ble_device` operational object whose
state moves among `unknown`, `present` and `absent`. Those transitions use the
normal operational state event path, so existing operational rules may react
without a BLE-specific automation engine.

When a camera reports a person and BLE reports an allowed device in the same
place within the configured skew window, Lodge records a valid-timed
`co_present` relationship. It is evidence that a device and an unidentified
person were present together. It is never an identity merge or proof that the
person owns the device.

## Durable transport

Each edge observer writes the complete signed payload to a local SQLite outbox
before publishing it. SQLite uses full synchronous commits. Broker PUBACK marks
a delivery attempt, but does not delete the row: deletion requires an
authenticated receipt proving Lodge retained the exact raw envelope. For a
valid report, the same database transaction also commits its normalized
ontology evidence. The default path is
`$XDG_STATE_HOME/lodge/hive/<observer-hash>.sqlite3`, falling back to the user's
local state directory. Use `--outbox` to put it on a monitored persistent disk.
The final observer status reports broker-confirmed attempts and rows still
awaiting ontology commit. A retained count that grows is an operator-visible
ingestion outage, not dropped evidence.

Every camera report and completed Bluetooth scan also records the edge's
broker connection state, retained outbox count, and age of its oldest retained
message on the existing `hive_sensor` time-series feed. These values describe
transport at capture time. They are sensor evidence, not arbitrary properties
on observed objects, and a replayed backlog remains attached to its original
capture time. The bridge retains one heartbeat per authenticated report rather
than collapsing several reports into the latest value in a flush window. A
camera capture loop attempts one due outbox row and a Bluetooth
scan attempts at most eight, so recovery cannot indefinitely starve current
sensing; repeated loops continue draining the FIFO until authenticated Lodge
receipts remove every row.

The bridge uses one stable MQTT 3.1.1 client identity per Lodge project, a
persistent subscription and manual acknowledgements. It stores the exact signed
MQTT bytes in the Main-only, project- and tenant-scoped raw-envelope ledger
before acknowledging delivery. For a valid report, raw retention and the
existing ontology ingestion commit in one database transaction. It then
publishes a signed receipt back to the originating observer. Redelivery is safe:
observations retain their normal source key and crop evidence retains the same
source reference, so replay cannot create a second record or media asset. If a
broker queue fills, restarts, or drops a queued delivery, the edge still has the
source payload and retries until that commit receipt arrives.

Authentication alone is not a successful ontology write. If a signed camera
message has no valid frame report, or a signed Bluetooth message has no valid
completed scan, Lodge retains the exact envelope with a rejected disposition
but creates no normalized observation. Its signed receipt says
`raw_retained_rejected`; a normal report says `normalized`. The edge deletes
either only after verifying that the receipt explicitly says the raw envelope
is retained and its content hash matches the exact bytes still in the outbox.
Reusing one observer/message ID with different bytes fails closed, and an old
signed receipt cannot delete a different payload that reused the ID.

Raw envelopes are canonical external evidence, not forkable ontology state.
They remain on Main even when branches simulate or reinterpret the world. The
manifest is immutable in both the application and database, and the object is
content-hashed and integrity-checked on retrieval and replay. The manifest
records the SHA-256 fingerprint of the HMAC key that authenticated it without
storing that secret. Payloads live
under the internal object-storage namespace, participate in configured
at-rest encryption, do not appear as files or raw JSON in user-facing UI, and
are retained for the lifetime of the project unless the project itself is
governedly deleted. Project deletion submits every retained envelope object to
the configured storage cleanup before removing its manifest; storage failures
are logged for operator reconciliation. Unsigned, invalidly signed, non-JSON,
and over-limit network input is not trusted source evidence and is not retained.

Broker persistence is part of the guarantee. Mosquitto's traditional
`persistence true` takes periodic snapshots and can lose an acknowledged
message in a broker crash. Lodge's production template at
`infra/mosquitto/hive.conf.example` instead requires Mosquitto 2.1's SQLite
persistence plugin with full synchronization and immediate flush. The focused
broker integration test kills and restarts Mosquitto after publishing while
the bridge session is offline, then proves the queued message is delivered.
Monitor the configured queue byte/message limits and the broker filesystem;
hitting either limit is an ingestion incident.

Production connections should use mutual TLS. Issue one client certificate per
observer and bridge, copy the ACL template, and pass the applicable files to
every command:

```bash
--broker hive-broker.internal --port 8883 \
--mqtt-ca-file /path/to/ca.crt \
--mqtt-cert-file /path/to/client.crt \
--mqtt-key-file /path/to/client.key
```

The client key must be mode 0600. Username/password authentication is also
supported over TLS through `--mqtt-username`, `--mqtt-ca-file`, and a mode-0600
`--mqtt-password-file`; never put a password directly in a process argument.
HMAC remains required with TLS: TLS authenticates and encrypts transport while
the signed payload preserves sensor provenance through broker storage and
replay.
