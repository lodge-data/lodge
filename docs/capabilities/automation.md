---
hide_table_of_contents: true
title: Pipelines
description: Run transforms, workflows, schedules, and governed operational actions with visible status.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Pipelines

Pipelines turn repeatable project work into durable runs. Lodge separates the definition of work from each
execution so operators can inspect inputs, output, status, timing, progress, cancellation, and failure.

Workflows are composed on a pipeline's canvas: a trigger starts the flow, and
steps run in the order the canvas connects them. Create one from **Library**
with **New**, then **Pipeline**.

<AnnotatedScreenshot
  src="/img/automation/automation-canvas.png?v=89966aa25ad1"
  width={948}
  alt="A pipeline canvas with a manual trigger node."
  caption="The canvas starts with a trigger. Add step attaches work to it; the run controls execute and pause the flow."
  callouts={[
    {label: "Trigger", x: 19.462, y: 31.736, width: 61.181, height: 29.009},
    {label: "Add step", x: 55.947, y: 9.151, width: 9.876, height: 6.038},
    {label: "Run pipeline", x: 95.992, y: 9.528, width: 2.954, height: 5.283},
  ]}
/>

<AnnotatedScreenshot
  src="/img/automation/automation-add-step.png?v=7dc2fdf57cbe"
  width={912}
  alt="The Add step dialog offering agent task, function, Python, and SQL steps."
  caption="Steps range from deterministic SQL and Python to governed agent tasks with tool policy and an audited transcript."
  callouts={[
    {label: "Step types", x: 3.399, y: 46.910, width: 93.202, height: 43.820},
  ]}
/>

## Pipeline primitives

| Primitive | Use |
| --- | --- |
| Transform | Deterministically create a table or derived asset from source assets |
| Workflow | Coordinate multiple steps, dependencies, and outputs |
| Schedule | Trigger bounded recurring work |
| Operation | Change an ontology object or call a governed side effect |
| Webhook | Notify or accept an external event through a scoped contract |

### Publishing results onto a video

The **Publish video markers** step (`video_annotations`) places one marker per incoming row on a video's timeline,
in the video's workspace, the surface people review it in. Configure:

- `video_id`: the video, picked from the project, or a `$trigger` binding so each webhook delivery marks the video it
  names.
- `label`: the marker text. `{column}` inserts that column's value, for example `Possession #{possession_index}`.
  `note` takes the same placeholders.
- `start_field`: the column holding the time in seconds. A column holding a list of times (or its JSON text) places
  one marker per time. `end_field` optionally turns each marker into a range.
- `entity_type` with `match_by`, `match_field`, and `match_property` (the same settings as **Write entity property**)
  to link each marker to the entity its row names. Rows that name no entity still get a marker.

Each run replaces the markers that step placed before and keeps every other marker, including ones people added.
Editing a placed marker in the video workspace makes it the editor's: later runs leave it as they left it. One step
writes one kind of marker, so possessions, crossings, and paint touches are three steps over the same rows.

A step can write a person's marker edits back to the entity each marker links to, so a correction made on the video
lands on the record (for example as a review label a model trains on):

- `corrected_start_property`: when a person moves one of the step's markers, its new time is written here.
- `corrected_end_property`: the new end time of a moved range marker.
- `corrected_times_property`: for a time column holding a list, the times of the entity's remaining markers from the
  step, as a list, whenever a person moves, relinks, or deletes one of them.

The write happens as the person who saved the markers, through the same checks as editing the record by hand
(`ontology.data.write`, the record's write policy, property restrictions), and commits together with the markers: if
the record edit is refused, the marker save is refused with the reason and nothing changes. A placed marker remembers
the step that placed it after it is edited, so later edits still correct the record. The step's current settings apply,
so adding these properties to an existing step covers markers it placed before. Markers a person added by hand, edits
made by an agent, and markers whose step was deleted or whose pipeline the person cannot see correct nothing.

The step writes as the pipeline's actor through the same gates as a person's edit: `asset.write.content`, the
project's IRB and export policy, read access to the video and to every linked entity (a link the actor may not read is
dropped and counted, the marker stays), and a provenance record per write. A row with an invalid time (negative, past
the end of the video, an end before its start) is reported in the run's error samples and places nothing. A
configured column that no incoming row has fails the step before anything is written. The run's counts report
markers placed, rows without a time, row errors, linked, unmatched, and ambiguous rows, and how many markers were
replaced and kept.

## Run lifecycle

Definitions do not imply success. A run moves through explicit states such as queued, running, succeeded, failed,
cancelled, or stalled according to the primitive. An operation run can also wait on a person, either before it runs
(`pending_approval`) or after its agent reports (`pending_output_review`). Worker-backed jobs persist operator-readable
progress and check for cancellation during long phases and external calls.

Use a function's dry run to inspect its output without creating a run or assets. A manual workflow run executes its
steps and can create assets or external effects.

Saved outputs, counts, and diagnostics require the access evidence recorded when
their step ran and the reader's current permissions. Older history without that
evidence is preserved. Its status, timing, cancellation, and rerun controls remain
available, with an explicit notice that saved results are withheld. Run the
pipeline again to produce results with fresh authorized evidence. Downloads and
saved events continue to require access to their contents.

The run list reports `content_withheld: true` for these records and clears their
content fields in the response. Individual run reads remain strict by default;
`include_unavailable=true` requests the same status-only representation. This
does not modify the stored history or certify its old results.

A step can fail before its input evidence is saved, for example when dispatch
fails and rolls back. Run reads still return that run and every step's status,
timing and attempt count. Only the failed step's counts, fingerprints, skip
reason and error samples are withheld. The step reports
`content_withheld_reason: "inputs_not_verified"`. Error messages can quote input
rows, so the run's error summary names the failed step and error type instead of
quoting the message. Steps that have input evidence still return their samples.

## Approval and side effects

Use approval policy when a run changes external state, sends communication, publishes data, or makes a consequential
ontology decision. Approval is part of the operation record, not an informal UI confirmation that disappears after
the request.

Where the domain permits, define an explicit reversal operation. Reversal adds a new audited event; it does not erase
the original decision.

## Actions on world records

An action can target a record of an operational type, which moves through declared states, or a record of a world
type: a part, a vendor, a person. A world record has no states, so an action on one:

- names no `allowed_source_states` or `resulting_state`, and is available on every record of the type;
- changes the record's properties and links, and can move the state of a linked operational record
  (`entity_ref: "linked:<relationship>"`, `param:<parameter>` or a list ref), but never its own state;
- is approved, run and recorded like any other action, and two actions on one record still run one after the other;
- can be run by someone who can't see every field of the record, unless the action reads or changes a field they can't
  see. An action that works from the whole record (an email, a function, an agent or a model) needs every field. On an
  operational record any hidden field refuses the action, because the record's state could reveal the value;
- appears with the other actions in the Ontology Studio action list, its problem check, and the map's actionable records.

A definition that names states for a world target is refused with the fields to drop. A world record that was merged
into another is refused at run time: propose the action on the record it was merged into. A rule on a world type can
watch a property, a schedule or an operation outcome, but not a state.

## Effect kinds

An operation type declares its writes as `effect_schema: {"version": 1, "effects": [...]}`. Effects apply in order,
in one transaction with the run. An unknown kind or key is refused when the operation type is saved, and the error lists
what the kind takes.

| Kind | Settings | Writes |
| --- | --- | --- |
| `update_target_properties` | `properties` | Properties of the run's target. |
| `adjust_target_numeric_properties` | `adjustments` | Atomic numeric deltas on the target (counters, scores). |
| `swap_entity_properties` | `entity_ref`, `properties` (names) | Swaps the named properties between the target and one other record. |
| `create_entity` | `entity_type`, `ref`, `canonical_name`, `properties`, `state` | A new record; `ref` lets later effects name it as `created:<ref>`. `state` is a declared state of an operational type. |
| `update_entity`, `update_entity_state` | `entity_ref`, `exclude_refs`, `state`, `properties` | The state and properties of one record, or of every record a multi-record ref names. |
| `create_relationship` | `relationship_type`, `from_ref`, `to_ref`, `exclude_refs`, `properties` | A link, or one link per record on the multi-record side. An existing link is kept. |
| `update_relationship`, `delete_relationship` | `relationship_ref` or `relationship_type` with `from_ref`/`to_ref`, `exclude_refs`, `properties` (update only) | One link, or every existing link a multi-record side names. |
| `upsert_related_entities` | `parameter`, `entity_type`, `identity_field`, `identity_property`, `canonical_name_field`, `relationship_type`, `direction`, `properties`, `relationship_properties`, `state` or `state_item_field`, `required_item_fields`, `max_items` (default 100, up to 5000), `item_links` | One record per item of an array parameter, found again by its identity, linked to the target. |

Effects name records with entity refs:

| Ref | Names |
| --- | --- |
| `target` (the default) | The run's target. |
| `entity:<id>` | One record by id. |
| `param:<parameter>` | The record whose id the run's parameter holds. |
| `created:<ref>` | The record an earlier `create_entity` effect created. |
| `linked:<relationship>` | The one record linked to the target by that relationship; none or several fails the run. |
| `target_property_entity:<property>` | The record the target's property names, by id or by name. |
| `linked_all:<relationship>` | Every record linked to the target by that relationship. |
| `param_all:<parameter>` | Every record whose id is in the run's array parameter (declared `"type": "array"`). |

## Acting on several records at once

When a relationship type names another project for one end, a `create_relationship` effect can select that end with `param:` or `param_all:`. The action reads the selected records from the owning project's Main. Both the proposer and the person authorizing the write must still have access when the action runs. A saved link and its audit history belong to the project that logged the action. Repeating the action with the same records reuses the link.

`linked_all:` and `param_all:` name any number of records, up to 1,000 in one run. They are accepted by `entity_ref`
on `update_entity` and `update_entity_state`, and by one side (`from_ref` or `to_ref`) of a relationship effect. A
relationship effect cannot fan out over both sides. An empty array, or a target with no such links, is a clean no-op.
Every id is checked before anything is written, so one unknown or archived id fails the run with nothing linked.

Link an escalation to every held job in one run:

```json
{"kind": "create_relationship", "relationship_type": "escalation_holds",
 "from_ref": "target", "to_ref": "param_all:job_ids"}
```

The same effect with `"kind": "delete_relationship"` unlinks every listed job; links that no longer exist are skipped.

`exclude_refs` leaves records out of the multi-record set; each entry is any entity ref. To approve one bid and reject
the rest on the server, run an action on the request:

```json
{"effects": [
  {"kind": "update_entity_state", "entity_ref": "param:winner", "state": "approved"},
  {"kind": "update_entity_state", "entity_ref": "linked_all:has_bid",
   "exclude_refs": ["param:winner"], "state": "rejected"}
]}
```

The app sends only the winner, and every other bid changes in the same transaction.

`upsert_related_entities` starts each new item in a state with `"state": "<state>"` (one declared state for every item)
or `"state_item_field": "<field>"` (each item's own); an effect takes one of the two.

## Recording who approved and ran an operation

A property value can bind a fact of the run itself with `{"run": "<field>"}`, rendered when the effects apply. The
fields are a fixed list; any other name is rejected when the operation type is saved.

| Field | Value |
| --- | --- |
| `id` | The run id. |
| `proposed_by`, `proposed_at` | Who proposed the run and when it was created. |
| `approved_by`, `approved_at` | Who approved it and when. `null` for a run that needed no approval. |
| `executed_by`, `executed_at` | Who executed it, and the moment its effects applied. |
| `proposed_by_name`, `approved_by_name`, `executed_by_name` | The display name of the same person. |

User ids render as UUID strings and times as ISO 8601. A `*_by_name` field renders the display name of the person the
matching `*_by` field names, looked up among the run's tenant, platform accounts, and the project's owners and members.
It is `null` when that field is `null` (deleting an account clears it), and also when the person is none of those or has
no display name; it is never their email.
`executed_by` is the person whose request executed the run: in a published app, the signed-in user, never the app.
`approved_by` is set only by the approval itself, and
an approval-gated run cannot execute before it, so the value is the real approver (or `null` for a run that was never
approved), never the proposer or an operator-supplied parameter. A governed sign-off
(approval restricted to a decision-authority role, self-approval refused) writes the signature onto the record:

```json
{"effects": [
  {"kind": "update_target_properties",
   "properties": {"signed_by": {"run": "approved_by"}, "signed_by_name": {"run": "approved_by_name"},
                  "signed_at": {"run": "approved_at"}}}
]}
```

Run bindings apply to property maps of `update_target_properties`, `create_entity`, `update_entity`,
`create_relationship`, and `update_relationship`, and to the item and relationship maps of `upsert_related_entities`
(including its `item_links`). In those item maps every item renders the same run's facts (`{"run": ...}`, or
`{"operation_run_id": true}`, the same value as `{"run": "id"}`), and `{"now": true}` renders the same instant for
every item, so a note written per item records who wrote it and when:

```json
{"kind": "upsert_related_entities", "parameter": "notes", "entity_type": "note",
 "identity_field": "key", "canonical_name_field": "title",
 "relationship_type": "note_on", "direction": "related_to_target",
 "properties": {"body": {"item_field": "body"}, "written_by": {"run": "executed_by_name"},
                "written_at": {"now": true}}}
```

Item maps otherwise render from `item_field` or `value`. They reject a `parameter`, `target_property` or
`target_entity_id` binding: each item renders from itself, not from the operation's other inputs.

## Values an effect writes

An effect writes entity properties under the same rules as any other write. Each value is checked against the
property's declared type and stored normalized (`"true"` becomes `true`). A value the type refuses (`"Yes"` for a
boolean) fails the run with 409, and nothing the run would have written is kept. A literal the type can never hold is
refused when the operation type is saved.

A property declared `temporal: true` holds a history, so an effect that sets it records a dated change and keeps the
value it replaces. The new value holds from the moment the run executed. When the run knows a different start, bind it
next to the value; this works in the property maps of `update_target_properties`, `create_entity`, `update_entity`,
`update_entity_state`, and the item maps of `upsert_related_entities`:

```json
{"effects": [
  {"kind": "update_target_properties",
   "properties": {"stage": {"value": {"parameter": "stage"}, "valid_from": {"parameter": "since"}}}}
]}
```

A dated binding for a property that is not time-varying is refused when the operation type is saved.

## Linking each item of a collection to other records

An `upsert_related_entities` effect creates or updates one record per item of an array parameter and links each one to
the operation's target. When each item also belongs to other existing records, list them in `item_links`. Every entry
adds one relationship per item, to a record the item names:

```json
{"effects": [
  {"kind": "upsert_related_entities", "parameter": "reservations",
   "entity_type": "stock_reservation", "identity_field": "reservation_id", "canonical_name_field": "label",
   "relationship_type": "reservation_for_lot", "direction": "related_to_target",
   "item_links": [
     {"relationship_type": "reserves_part", "entity_type": "part",
      "item_field": "part_number", "match": "property", "match_property": "part_number"},
     {"relationship_type": "reserved_by", "entity_type": "person",
      "item_field": "requested_by_id", "match": "id"}
   ]}
]}
```

- `match: "id"` reads an entity id from `item_field`. `match: "property"` finds the `entity_type` record whose
  `match_property` equals the item value, compared ignoring case, and fails if more than one record matches.
- `direction` is `related_to_linked` (the default, from the new record to the named one) or `linked_to_related`.
- `relationship_properties` renders from `item_field` or `value`, the same as the effect's own item maps.
- Every named record must already exist in the operation's project and must not be archived. The whole collection is
  resolved before anything is written, so one unknown id or key fails the run with the item's index and field and
  writes nothing.
- Item link fields are checked when an agent reports, so a missing or malformed id comes back as a correctable
  rejection.
- Each link is an upsert. Running the action again reuses an existing link of the same type between the same two
  records, including one added by hand, and merges any relationship properties into it.

An effect accepts up to 16 item links. Saving the operation type checks that each relationship type is active and
allows the record types at both ends.

## State changes decided by the operation

An `update_entity` or `update_entity_state` effect names its `state` literally (`"state": "approved"`) or binds it to a
value the run produced (`"state": {"parameter": "next_state"}`). A function-backed operation lists `next_state` in
`adapter_config.output_parameters` and declares it in `parameter_schema` (for example `{"type": ["string", "null"]}`);
the function then decides whether the state moves. A bound state follows these rules:

- It resolves when the run executes. `null`, or a parameter the run never received, skips the whole effect, including
  the properties it would write. Any other value must be one of the target type's declared states.
- It may only change the operation's target (`entity_ref` absent or `"target"`), and the bound parameter must be
  declared in `parameter_schema`. It cannot be combined with `resulting_state`, which is applied after the effects.
- The transition is recorded like any other operation transition: a state history row and an
  `ontology.object.state_changed` event carrying the run id, with the effect's property writes attributed to the run.
- If it resolves to an unknown state, the run fails and none of its effects are written.

Every operation state change, literal or bound, respects terminal states. An operation can leave a state marked
`terminal` on the entity type only when the object is the run's target and the operation type lists that state in
`allowed_source_states`. An operation without that declaration can still run on a terminal object and update its
properties; it cannot move it out.

For example, a governed evaluation that re-runs on a signed record can withdraw the signature in the same step as its
result write:

```json
{"effects": [
  {"kind": "update_target_properties", "properties": {"run_hash": {"parameter": "run_hash"}}},
  {"kind": "update_entity", "state": {"parameter": "next_state"},
   "properties": {"signed_run_hash": {"value": null}, "signed_by": {"value": null},
                  "signature_withdrawn_reason": {"parameter": "withdrawal_reason"}}}
]}
```

The function returns `next_state: "awaiting_signature"` and a reason when the new `run_hash` differs from
`signed_run_hash`, and `null` for both otherwise.

## Agent-task operations and output review

An operation whose execution adapter is `agent_task` asks an agent a question about one object. The agent runs in a
worker after the run is approved (or approved automatically). It establishes values by reading the object's documents
and evidence, then reports them with the `report_operation_result` tool. The reported values are merged onto the run's
parameters and validated against the operation type's `parameter_schema`, exactly as an operator's input would be. The
operation's `effect_schema` then writes them to the ontology. A parameter the agent did not report is left untouched on
the object; a run whose agent reported nothing fails without writing anything.

A report that fails validation is handed back to the agent rather than recorded. The rejection lists every schema
problem at once, each with its field path (for example `facts[3].quote`), the value's word and character counts for
pattern and length limits, and the field's `description` from the schema, so writing a useful `description` on each
parameter is how an operation author tells the agent what a rule means. Collections written by an
`upsert_related_entities` effect are also checked for missing or duplicate identities at report time. The agent is told
to correct everything and report again; a run in which every report was rejected fails with the number of rejected
calls and the last rejection as its error.

By default the effects apply as soon as the agent reports, and the run succeeds. Set
`approval_policy.review_agent_output: true` on the operation type to put a person between the agent and the ontology.
The key is accepted only on `agent_task` operation types. With it set:

- When the agent finishes reporting, the run moves to `pending_output_review` and holds the reported values in its
  parameters. Nothing is written: no property, relationship, or state change, and no `ontology.operation.succeeded`
  event. The worker's own execution completes normally.
- Every approver in the project receives an approval request whose payload carries `review: "agent_output"`, and the
  run appears in the approvals queue and its count beside proposals waiting to run.
- A reviewer can correct the reported values first, through the same parameter and target-property edits a pending
  proposal allows. Only someone who could approve the output may edit it, and the merged result is validated against
  the parameter schema again.
- Approving the run applies the effects and the resulting state once, inside a savepoint, and succeeds the run in the
  same request. There is no separate execute step, so approving also needs `operation.run.execute`. The approval
  names the run's `review_version` as the reviewer read it; if the values changed since, it is refused with `409` and
  the reviewer reloads. Execution is checked again at that moment: the operation type must still be active, the target
  must still be in an allowed state without blocking properties, no cancellation may be pending, and the held values
  must satisfy the parameter schema. If an effect fails, nothing is written and the run is marked failed.
- The review card shows which values the agent reported. When the run recorded quote checks for its citations, the
  card also shows each cited item as verified or not found on the cited page, with a count. The checks inform the
  decision; they never block it.
- Rejecting the run cancels it without writing anything. When the operation declares `request_revision`, a reviewer
  can instead send the target to its revision state.

The same reviewer rules apply as for a proposal: `approver_roles` limits who may decide, and with
`allow_self_approval: false` neither the proposer nor the user who launched the agent may approve its output. Neither
the agent's own operation-run control tool nor App Workspace app code can approve, reject, or edit held output, since
the point of the review is that a person accepts what an agent reported.

Roll out the release that adds output review to the agent worker before enabling `review_agent_output` on any
operation type. A worker running an older release ignores the key and applies the agent's output immediately. Run reads name the reviewer in `output_reviewed_by_display_name` and the person who
approved the run to go ahead in `approved_by_display_name`.

## Idempotency and retries

A retry can repeat delivery, so writes need a stable idempotency boundary. The system should distinguish a run that
failed before effects from one whose effect succeeded but whose acknowledgement failed. Blind retry is not recovery.

## Lodge Free compute

SQL and Python transforms share a 120-minute monthly measured allowance. Ontology operations built in the tutorial use the
ordinary operations runtime; model-assisted pipelines additionally consume the lifetime model-token allowance.

## Put a workflow into operation

1. Write down the trigger, exact input asset or event, output, allowed side effects, owner, retry boundary, and stop
   condition before creating a definition.
2. Run the smallest representative input manually. Confirm its source revision, output rows or asset, lineage, and
   measured resource use.
3. Make repeated delivery safe with the primitive's idempotency key, stable source identity, or current-run guard.
4. Add approval for external or consequential effects and an explicit reversal when the domain supports one.
5. Enable a schedule or external trigger only after the manual run is correct.
6. Observe the first scheduled run through queued, running, and terminal state. Exercise cancellation on a safe test
   run so it is a real control rather than untested interface copy.

The expected result is one durable definition and a separate run record for every attempt, with exact inputs, output,
progress, actor or trigger, timing, error, and cancellation state. A schedule firing is not success; the terminal run
and its output are success evidence.

## Common failures

| Symptom | Meaning | Response |
| --- | --- | --- |
| Duplicate output after retry | The write boundary is not idempotent | Stop recurrence and repair identity or idempotency before rerunning |
| Queued indefinitely | No healthy worker accepted the job or dispatch was lost | Inspect persisted dispatch/lease state and restore the worker; cancel if the run cannot resume |
| Running with no progress | Worker heartbeat without useful phase progress | Inspect the current phase and external call; use cooperative cancellation rather than killing shared workers |
| Approval never executes | The approved run, parameters, or execution worker is unavailable | Inspect the same run ID; do not create a replacement that loses the approval record |
| Monthly compute exhausted | Measured SQL/Python runtime reached policy | Wait for the next window or move the workflow to an appropriate plan |

For inbound integrations, see [external pipeline triggers](../api/external-automation-triggers.md). For recurring
operator controls, see [scheduled tasks](../admin-panel/scheduled-tasks.md).
