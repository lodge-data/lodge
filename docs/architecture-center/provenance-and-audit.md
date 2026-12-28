---
title: Provenance and audit
description: Understand evidence chains, source locators, operation history, and review behavior.
---

# Provenance and audit

Lodge records how data was produced and how decisions changed it. The default product view explains that chain in
plain language; exact IDs and locators remain available for expert inspection and export.

## Provenance model

Provenance nodes identify assets, materializations, entities, operation runs, and other durable resources. Directed
edges describe transformations or derivations. Source locators narrow an edge to the relevant row, passage, page,
cell, or provider record where supported.

Structured CSV and workbook ingestion retains the original File asset. Its extraction locator uses a zero-based
`table_index`; workbooks also carry a bounded `sheet_name` and zero-based `sheet_index`. The derived DataTable
locator carries the extraction table index. These values remain in lineage and asset links, so a reviewer can
identify the source sheet without losing access to the complete original file.

Property-level provenance is important for operational objects: source-mapped properties may come from a table row,
while owner, review note, or resolution can be written later by an operation.

Values inherited from Main keep their recorded evidence, source names, and exact profile summaries when opened
in a branch. Evidence reads follow the value's owner while retaining tenant, project, and property-access checks;
unrelated branch evidence is excluded.

## Human-readable source chains

A source chain should answer questions such as:

- “mapped from row `EXC-1042` in Delivery exceptions”;
- “linked to Supplier `SUP-100` through the approved mapping”;
- “resolution summary written by Resolve alert run”;
- “answer cited from a specific document passage.”

Counts of nodes and edges are secondary. Reviewers need the business meaning first and graph metadata only when
drilling down.

The asset graph limits discovery by depth, node count, edge count, and a time budget checked between database
reads. When discovery stops early, it also completes recorded links between the selected assets within the
requested depth and remaining edge allowance. This adds no assets or inferred dependencies: a source table can
remain connected through its recorded transform even when farther sources were not explored. The response keeps
its partial-discovery flags and includes that bounded completion read in elapsed time; the time budget is not a
database statement timeout. Current tenant, branch, project, and asset permissions apply to these links as well.

## Computed values and staleness

A property value written by an operation run, or by a pipeline's `property_writeback` step, is a computed value. Its
provenance row names the producing run: `ontology_operation` with the run id, or `workflow_automation` with the
pipeline run and step in `source_locator`. The run also records what it read in `computed_value_inputs`, one row per
input entity with a fingerprint of each input property and the entity's valid-time window. Inputs are read before the
run writes, keyed by logical entity id so a branch working copy and its Main row count as one input, and anything the
run itself wrote is left out.

What counts as an input:

- A function-backed operation reads the whole target and every entity in its stored graph snapshot.
- Any other operation reads the target properties its effect bindings name (`target_property`,
  `target_property_entity:<name>`). Run parameters are fixed facts of the run and never make a value stale.
- A writeback step reads every entity its upstream `ontology_query` steps returned in the same run, with the
  properties each query returned.

`GET /api/ontology/entities/{id}/computed-values` (SDK `getEntityComputedValues`, MCP
`get_entity_computed_values`) and the `computed_value` field of the property provenance read report, per computed
property still in force, whether any input changed since its run. `changed_inputs` names each input entity and the
changed properties the caller may read. An input that was removed, archived, or is not readable by the caller is
reported as `unavailable` with a null id, name, and type, so the answer never reveals a hidden record. An input that
has since been merged into another record is compared with, and reported as, its survivor, so edits made after the
merge still mark the value stale. `rerun` says
how to produce the value again, and the new run's values and inputs replace the old ones, which clears the stale state.
An operation `rerun` includes the run's `parameters` only for a caller with `operation.run.read`, the same capability
the operation-run reads require. A value a person or another
writer has since replaced is no longer computed and is not reported.

The check is lazy and bounded by the inputs of the runs behind one entity's values. It does not track relationship
changes or entities that appear after the run. An operation whose effects bind no target property and use no function
records no inputs, and its values report `inputs_recorded: false`.

## Audit history

The end-to-end ontology audit executes under the selected project's tenant scope and restores the caller's prior
scope on success or failure. Running an operator audit must not change the tenant used by subsequent work.

Audit events record the actor, tenant, project, action, target, time, and result appropriate to the event. Operation
runs add validation, approval, execution, success, failure, and cancellation events. Object-state transitions preserve
the lifecycle even when short-lived event infrastructure is later retained or purged differently.

## Complete values and previews

Lodge stores complete source and output values before deriving summaries or previews. A bounded UI panel may show a
preview for usability, but it must provide an obvious route to the full value. Silent truncation is a correctness bug.

The entity-property provenance endpoint returns evidence in stable keyset pages ordered by `(created_at DESC, id
DESC)`. Clients pass the opaque `pagination.next_cursor` as `cursor` until `has_more` is false; there is no terminal
offset cap, so the full evidence history remains reachable. A cursor continues the original snapshot: newer evidence
appears on a fresh first page rather than being inserted into an in-progress traversal.
The first page uses an exact summary from a fresh entity profile when available. Otherwise it explicitly reports
`unavailable_profile_refresh`; it does not scan the entire evidence history to answer a page request. Continuation
pages remain bounded keyset reads, and clients retain available first-page metadata while paging. Content/export,
subject, and marking controls apply before entity or relationship provenance is returned; denied properties return
redacted evidence without navigation cursors.

## Preserved duplicate evidence

The 0529 provenance natural-key migration archives every removed duplicate row in
`ontology_property_provenance_dedup_archive` before deleting it from the live table. The `archived_row` JSONB value
is the complete original row; `original_provenance_id`, `survivor_provenance_id`, `migration_revision`, `reason`, and
`archived_at` make the change auditable. Operators can retrieve an archived row with:

```sql
SELECT archived_row
FROM ontology_property_provenance_dedup_archive
WHERE original_provenance_id = :provenance_id
ORDER BY archived_at;
```

The archive is retained across a 0529 downgrade so the removed evidence remains recoverable.
Cleanup only deletes a still-duplicate live row whose complete contents match its archived version. If a concurrent
write changes that version or introduces another duplicate, the migration refuses to converge rather than deleting
unarchived evidence. Conflicting evidence requires operator review; do not remove the archive or bypass the check.
Concurrent unique-index creation commits the preceding archival transaction before building the index. A failed
build therefore can leave completed archival work and an invalid index; the next upgrade repairs the invalid index,
but changed or conflicting evidence can still require review before that retry succeeds.

## Review procedure

1. Identify the current object, asset, or decision.
2. Open its upstream evidence and confirm source asset and materialization.
3. Inspect the exact locator and full source value.
4. Distinguish source-derived properties from model- or operation-written properties.
5. Inspect actor and operation history.
6. Confirm later corrections or reversals were appended rather than replacing history.

## Transform source snapshots

SQL and Python transforms pin the transaction of every referenced DataTable before execution, including
aliased SQL inputs and joins. A source update during execution does not move that execution onto a newer
snapshot. DataTable cell references in `__lodge_lineage` receive the exact transaction read by the
executor. An explicit conflicting transaction or a cell reference to a table the query did not read
fails before the output is written. Transform authors should omit the source transaction from recurring
SQL or Python; the executor supplies it on each run. Existing source access and branch rules still apply.

SQL expressions that serialize a whole row, such as `to_json(source_alias)`, depend on every
column in that input row. The source trail shows those dependencies as cells in the contributing
row. Python transforms record known output-cell dependencies with the `__lodge_lineage` sidecar;
unrecorded dependencies remain unknown rather than being inferred from equal values.

For Python expression dependencies shared across rows, return a `__lodge_column_sources`
column containing an object (or JSON string) mapping output names to lists of
`{"input": "input_name", "column": "input_column"}`; `table_id` may replace `input`. One row may carry the declaration
and the others may be null. Multiple declarations are combined without truncation. The executor
checks each reference against the schema of the input snapshot actually read, strips the metadata
column, and stores the dependencies in the immutable output schema. Row evidence narrows these
expression dependencies to contributing rows; use `__lodge_lineage` for exact cell assignments.
