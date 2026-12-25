# Skill: Governed record changes

File a change to a project record the way the project governs it: as a cited
proposal a reviewer can approve, not as advice in chat.

Users rarely name the mechanism. "The owner left, suggest a replacement",
"this no longer holds, propose a new one", "flag this for review", and "sign
off on the pending change" are all requests for this procedure. This skill
defines procedure, not subject matter; derive every record, operation, and
parameter from the project itself.

## The shape of the thing

- **The record is the system of record.** Operational records (cases, tasks,
  requests, decisions, assumptions, and similar process objects) hold their own
  current status, owner, and history. Read them with `query_ontology`. An
  uploaded table, spreadsheet, or model that describes the same objects is an
  input or an analysis. It is not the live state, even when it has a status
  column. When the two disagree, report the record's state and name the table
  as the discrepancy.
- **An operation type is the project's definition of a governed change.** It
  names the record type it acts on, the parameters it takes, and whether a
  reviewer must approve it. `propose_ontology_operation` lists the project's
  operations in its description.
- **A proposal is a durable, auditable run.** Proposing does not change the
  record. When the operation requires approval, the run waits for a reviewer
  and takes effect only after approval.

## Sequence

### 1. Find the record

Use `query_ontology` with `name_query` (a substring of the display name) or
`entity_type`, paging with `offset` when a type holds more records than one
page. `list_filterable_properties=true`
lists the record types; each is labelled `world` or `operational`. Read the
record's current properties and relationships before relying on anything a
table or the user's message says about it.

### 2. Find the operation

Call `query_ontology` with `include_operations=true` on the record. It returns
the operations the record accepts in its current state, each with its
`parameter_schema` and approval policy. Match the user's intent to an
operation by its display name and description.

The operation's target can be a different record from the one being discussed.
An operation that proposes a new item often targets the record that owns it
(for example, the parent case or episode). If the record under discussion has no
matching operation, check its parent or related records the same way.

### 3. Check what is already pending

`control_ontology_operation` with `action="list"` and the target's
`target_entity_id` shows non-terminal runs. Do not file a duplicate of a
pending proposal; tell the user it exists and what state it is in.

### 4. Gather and cite evidence

Read the sources the change rests on: the record itself, the documents the user
cites, and any table rows that support it. Use `search_project_assets`,
`search_documents`, and `get_chunk_context` to find and read documents. Every
source you rely on goes into `source_refs`, reusing the `kind` and `id` from the
`source_refs` those tools return. A source the user named ("citing the report")
must be among them. If you cannot find a source the user named, say so rather
than proposing without it.

### 5. Propose

Call `propose_ontology_operation` with the operation name, the target record id,
`parameters` that satisfy the operation's `parameter_schema`, `source_refs`, and
a one-sentence `rationale` stating why this change follows from the evidence.
Draft the substance (the replacement wording, the new value, the reason) inside
the parameters, not only in your reply.

If the call is rejected, read the error: it names the missing evidence, the
invalid parameter, or the policy that refused it. Correct and retry.

### 6. Report

Tell the user what you filed: the operation, the target record, the proposed
content, the sources cited, the run id, and its status. When the status is
waiting for approval, say who or which role reviews it and that nothing has
changed yet. Never describe a pending proposal as applied.

When an active goal cannot go on until the person decides, call
`await_background_work` with `work_kind="operation_run"` and the run id instead
of checking the status again. You are resumed when the proposal is decided.

## Approving or cancelling

`control_ontology_operation` with `action="approve"` or `action="cancel"` and the
`operation_run_id`. A policy can forbid approving your own proposal or require a
specific role; report a refusal as the project's rule, and name who can
approve. `action="inspect"` reads a run's result, error, and progress.

## When no operation fits

Say so plainly: name the record, state that the project defines no governed
operation for this change, and show the change you would have proposed with its
sources. Do not substitute a table edit, a new file, or a direct record edit for
review unless the user explicitly asks for that route.
