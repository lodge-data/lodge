---
hide_table_of_contents: true
title: Data Map
description: Model business objects, relationships, operational states, and governed actions over source data.
---

import AnnotatedScreenshot from '@site/src/components/AnnotatedScreenshot';

# Data Map

The Data Map organizes the things your project tracks and how they connect. It also holds the stages and actions your team uses to get work done. Open the [Data Map](./ontology-studio.md) from your project to explore and manage it. [Network workspaces](./network-workspaces.md) let you explore connected information visually.

In plain language, the Data Map gives Lodge a shared answer to four questions:

1. **What things matter?** Kinds describe people, organizations,
   places, resources, cases, and other business concepts.
2. **How are they connected?** Link kinds express meaningful links
   between those objects.
3. **What condition is each thing in?** Work kinds add lifecycle state
   for work that can be opened, reviewed, resolved, or reversed.
4. **What may happen next?** Operations define the typed, permission-aware,
   and possibly approval-gated changes available from each state.

The Data Map is not a copy of every source column and it is not a second
authorization system. It is the smallest useful model that lets applications,
agents, and pipelines work from the same objects, relationships, evidence,
and action rules. Start with [What is Lodge?](../getting-started/what-is-lodge.md)
if these concepts are new.

<AnnotatedScreenshot
  src="/img/getting-started/data-map-current.png?v=e93e73789935"
  width={948}
  alt="The Data Map showing Supplier, Facility, and Shipment kinds."
  caption="The Data Map gives the project a shared set of kinds. The Links tab shows how kinds can connect."
  callouts={[]}
/>

## Kinds

A kind defines a project-scoped concept, its display name, details, and category.

- **World objects** represent real-world identity, such as a supplier or facility. Identity resolution may reconcile
  records that refer to the same thing.
- **Operational objects** represent process state, such as a delivery exception or review case. They use deterministic
  process identity and do not merge merely because properties look similar.

Property definitions specify names and value types. Source mappings decide which table columns populate them.

## Link kinds

A link kind defines the allowed source and target kinds, cardinality, display name, and optional details.
Materialization creates relationship instances only when the target identity resolves. Unresolved targets remain
observable rather than inventing placeholder objects.

In the Logistics Control tutorial, every Delivery exception is **raised by** one Supplier and **impacts** one Facility.

Entity profiles and network windows fetch the selected relationships through indexed bundle IDs before expanding
source observations. Every matching observation remains available as evidence; repeated observations retain their
combined time bounds and review state. The selected project, tenant, and branch constrain these reads.

The entity profile's **Relationships** tab uses compact rows with the relationship type, linked object,
direction, and any validity dates. Records that describe the same link and interval share one row. Expand
it to inspect the endpoints, supporting records, evidence, and individual editing actions. **Load more**
retrieves additional records when the profile shows a partial list.

## Tabular mappings

A mapping defines identity columns, display-name column, property mappings, relationship mappings, source schema
fingerprint, and provenance mode. Mappings are versioned and approved. Materialization runs retain counts, failures,
source transaction, and output locators.

A relationship can target a mapping of another project in the organization when its link kind declares that
project and kind for the target side. In the relationship step, targets from other projects are grouped under the
project name and only show mappings of the declared kind. A run links a row only to records that both the person who
activated the mapping and the person who starts the run can read. Rows without a readable match count as unresolved.

To link one record by hand, open the record and choose **Link to record**. Pick a link kind this record's kind can
take part in, search for the other record in the project that link kind names, and save. You need permission to change
data in this project and to read the other record. Changing or removing the link later needs the same access. A link
added this way shows a remove button in the record's relationships list. Links that a pipeline or mapping wrote do not.

Use identity columns that are stable in the source system. Register a custom identity namespace only when a column is
a real-world identifier; ordinary row keys do not need to pretend to be a global identifier.

In **Source evidence**, use the automatic setting or choose how evidence is recorded. Both choices retain source-row
evidence. Using source rows stores fewer records and derives property sources when needed; recording each property
stores separate evidence and may take more time and space.

## Operational states

Operational type configuration declares an initial state, allowed states, terminal states, and display labels. Each
object has one current-state row and append-only transition history. Applications read the current state for speed and
the transition table for the durable lifecycle.

## Operations

An operation type declares:

- target object type and allowed source states;
- typed input parameters;
- resulting state;
- approval policy;
- execution adapter and side-effect contract;
- typed ontology effects such as property updates.

Submitting an operation creates a run. Validation, approval, execution, effects, transition, and failure are recorded
as distinct lifecycle events. Consequential adapters can run through workers; an application never obtains authority
to bypass the operation contract.

Operation types are edited in place, so each one keeps an append-only revision history. Creating a type records
revision 1, and every save that changes its policy (name, target type, allowed and resulting states, approval policy,
parameter and effect schemas, adapter and adapter configuration, side-effect kind, or status) records the next
revision with the canonical definition and its SHA-256. A save that changes only the display name or description, or
nothing at all, records no revision. A run records the revision it was proposed under
(`operation_type_revision_id`) and the one it executed under (`executed_operation_type_revision_id`), so an edit
between proposal and execution stays visible. A function-backed run also records `function_source_sha256`, the digest
of the exact function source it handed the sandbox, kept even when the function fails. Runs created before revisions
existed carry NULL for all three. `GET /api/ontology/operation-types/{id}/revisions?project_id=` lists a type's
revisions, newest first, to anyone who can read the type.

## Build the smallest useful model

Start with the objects, links, states, and actions required for one operator decision. Prove source identity and
reversal behavior before broadening the model. A large catalog without an operational workflow is not a useful
Data Map.

## Build from a table

Before mapping, verify the source table's complete row count, schema, live transaction, and stable key. Then:

1. Open **Data Map → Blueprint** and define the smallest kinds needed for the decision. Choose **Real-world thing (people, places, companies)**
   for real-world identity and **Piece of work (orders, tickets, jobs)** for workflow items.
2. Add details with plain-language display names. Avoid copying every source column when the property will
   not be searched, displayed, related, or acted upon.
3. Define link kinds with exact source and target kinds and human-readable verbs.
4. Create a tabular mapping. Select identity columns, display-name column, properties, relationship target keys, and
   provenance mode. Validate the source schema fingerprint.
5. Approve and materialize the mapping. Watch the durable run through row processing, provenance, relationship, and
   profile phases.
6. Compare created, updated, unresolved, and failed counts to the source. Open representative objects and trace them
   to exact rows before an application depends on the model.

For an operational type, continue in the same studio:

1. Declare initial, allowed, and terminal states.
2. Define each operation's allowed source states, typed parameters, result state, approval policy, and ontology
   property effects.
3. Add an explicit reversal operation where the business decision can be reversed.
4. Test valid, invalid-state, duplicate-open-run, approval, failure, and reversal behavior on representative objects.

The tutorial's expected result is 4 Suppliers, 3 Facilities, 8 Delivery exceptions, 16 typed links, 8 current-state
rows, and four operation types. Materialization counts that differ from those source facts indicate a mapping problem,
not a harmless display discrepancy.

## Common failures

| Symptom | Cause | Response |
| --- | --- | --- |
| Two records became one world object | Identity key or resolution rule is too broad | Inspect source contributions, correct identity policy, and rematerialize through the governed path |
| Duplicate operational objects | Process identity depends on mutable fields or row position | Map the source system's stable case/exception ID |
| Relationship count is low | Target rows were absent or target key mapping did not resolve | Inspect unresolved target samples and materialize target types first |
| Materialization is stalled | Worker lease expired or post-row phase is incomplete | Inspect phase/heartbeat and use the run's retry or cancel control |
| Action is unavailable | Object is in a disallowed state or caller lacks capability | Read current state and operation definition; do not patch state directly |
| Reversal erased evidence | Current state was edited outside operations | Restore from audit evidence and require an append-only reversal operation |

Builders can inspect the full workspace behavior in [Data Map](./ontology-studio.md)
and the app action contract in [App Workspaces](../app-workspaces.md).
