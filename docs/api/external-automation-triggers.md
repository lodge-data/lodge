# External pipeline triggers

External triggers let a source system start a Lodge pipeline by sending a
signed JSON event. Every pipeline has a trigger node on its canvas. Select
that node, choose **Webhook** in the trigger inspector, and save. Then open
**Endpoint, secret, and test**, provision the trigger, and copy the endpoint and
signing secret into the source system. Drag an edge from the trigger to every
step that should start when an event arrives.

The signing secret is displayed only when provisioned or rotated. Lodge stores
it encrypted at rest. Rotating it invalidates the prior secret immediately.

## Request contract

The endpoint has the shape `POST /api/external-triggers/{trigger_id}/events`;
Pipeline shows the exact URL for your trigger. Send `POST` to it
with:

- `Content-Type: application/json`
- `X-Lodge-Timestamp`: current Unix timestamp in seconds
- `X-Lodge-Event-Id`: stable, source-generated event identifier
- `X-Lodge-Signature`: `v1=<hex HMAC-SHA256>`

Build the signed bytes exactly as:

```text
timestamp + "." + event_id + "." + raw_request_body
```

Do not parse and re-serialize the body between signing and sending it. Lodge
rejects timestamps outside a five-minute replay window. Repeating the same
event ID and identical payload returns the original run; reusing an event ID
with a different payload is rejected.

```python
import hashlib
import hmac
import json
import time
import uuid

event_id = str(uuid.uuid4())
timestamp = str(int(time.time()))
body = json.dumps(
    {"truck_id": "a0000149-0000-4000-9000-000000000149", "reason": "engine fault"},
    separators=(",", ":"),
).encode()
canonical = timestamp.encode() + b"." + event_id.encode() + b"." + body
signature = hmac.new(SIGNING_SECRET.encode(), canonical, hashlib.sha256).hexdigest()

headers = {
    "Content-Type": "application/json",
    "X-Lodge-Timestamp": timestamp,
    "X-Lodge-Event-Id": event_id,
    "X-Lodge-Signature": f"v1={signature}",
}
```

Accepted events are schema-validated, rate-limited, persisted with their full
payload and payload hash, and linked to the resulting pipeline run. The pipeline workspace shows recent accepted event IDs and run status. Use **Test sample event**
to execute the configured example payload in the sandbox before activation.

## Trigger payload bindings

Pipeline nodes bind event fields explicitly. A binding is stored as an exact
object, for example `{"$trigger": "truck_id"}`. The path must be declared in
the trigger payload schema. Lodge validates bindings against the configured test
payload before saving and resolves them only for a trigger event (a signed
external event, a run started with inputs, or the sandbox test). It does not
interpolate strings or accept unresolved placeholder IDs.

## Run with inputs

A person can start the same run from inside Lodge without the source system.
In the pipeline workspace, **Run with inputs** opens a form with one field per
property of the trigger's payload schema: text, numbers, a choice for an
`enum`, a switch for a boolean, and a project picker when the field is bound
into a step setting that picks a project object (a video, for example) or the
schema property declares `"x-lodge-picker"`. Required fields are marked, and
**Run** stays disabled until they are filled. A required field the form cannot
express, such as a nested object, is named and the run cannot start there.

The form starts a live run of the webhook trigger exactly as a signed event
would: the inputs are validated against the payload schema, recorded as an
accepted event in **Recent accepted events**, rate-limited with the trigger's
limit, and bound into steps through `$trigger`. The run records the person who
started it. Validation is stricter than the signed path in one respect: a field
the schema does not declare is refused unless the schema sets
`additionalProperties`.

In a project branch, the run and its inputs belong to that branch. The branch
run records its event ID and payload for idempotent retries, without adding an
event to Main's live delivery ledger. Reusing an event ID with different inputs
returns a conflict. Main and sibling branches can use the same event ID
independently.

API clients and agents use the same path:

```http
POST /api/admin/pipelines/definitions/{definition_id}/triggers/{trigger_key}/runs
Content-Type: application/json

{"payload": {"video_id": "a0000137-0000-4000-9000-000000000137", "league": "mens"},
 "event_id": "game-401638580"}
```

It needs the same permission as starting a pipeline run (`tenant.pipeline.manage`,
or a project API key whose owner holds it, with `write:pipelines`). `event_id`
is optional: re-sending an `event_id` with identical inputs returns the original
run, a different payload under a used `event_id` is rejected with 409, and
omitting it starts a new run each time. Invalid inputs return 422 naming each
field. The runs endpoint (`POST .../definitions/{definition_id}/runs`) refuses
`external_trigger_payload` in `input_fingerprints`, so trigger inputs always go
through this validated path. The pipeline agent's `run` action takes the same
inputs as `trigger_inputs`.

## Business-outcome tests

Pipelines remain draft until every saved test case passes on the
current definition version. A test case contains a realistic trigger payload
and explicit expectations for the steps that must run and the work they must
produce. Supported expectations cover step status, selected row count,
governed operation count, and output count.

Test cases execute through the normal pipeline runtime inside the ontology
test sandbox. Lodge evaluates the expectations after the run finishes and
marks the run failed when the workflow completes without producing the expected
business outcome. A successful node graph without a passing test report is not
eligible for activation.

Pipeline's Test Cases view shows each expectation with its actual and
expected value. The pipeline agent must create or preserve these cases, run
them after changing a workflow, and inspect the assertion report before it can
describe the workflow as ready.
