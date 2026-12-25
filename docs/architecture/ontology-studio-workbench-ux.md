# Ontology Studio workbench contract

Saving extraction settings also checks the source's compiled readiness. A saved
policy can still require matching rules or another dependency; the editor stays
open and names that remaining setup. Each missing type has a save-and-configure
action that preserves the extraction scope before opening its matching setup.
Unbounded extraction uses the explicit Any object type matching policy. Saving
extraction settings never invents matching rules or starts an extraction run.

Ontology Studio is a collection of durable operator workbenches. A guided flow may create or configure an object, but it never becomes the place an operator must return to understand that object.

## Interaction contract

Every section follows the same lifecycle:

1. The workbench opens on persisted project state.
2. Lists, canvases, queues, histories, and monitors remain navigable without entering an authoring flow.
3. `New`, `Configure`, and other multi-decision actions open a bounded guided flow.
4. The final step states the exact scope, policy, automatic actions, review behavior, and material runtime consequences.
5. Saving returns to the workbench with the saved object selected.
6. Starting work returns to the workbench with the created run selected and live progress visible.
7. Existing configuration can be inspected and edited from the workbench.

Simple reversible changes such as filtering, selecting, enabling a display option, or adding a snapshot label do not need a walkthrough. Destructive or autonomous actions still require their normal approval gate.

All multi-step configuration flows use the shared
`ConfigurationWalkthrough` shell. The shell owns bounded sizing, progress,
scrolling, navigation, validation errors, and the persistent final action.
Domain editors own only their step content and validation. This keeps the
interaction consistent without duplicating domain state or replacing the
durable workbench.

## Section ownership

Build is the first mode and the default for new Studio visits, opening Overview.
Explicit section links retain their target; legacy Operations workspace links
continue to open Objects in Operate.

Build owns Overview, Schema, Extraction, Resolution, Curation, Validation, and
Library. Operate owns Objects, Actions, and Automations. Resolution's identity
rules remain inside Resolution; Automations are operational triggers that run
Actions.

| Section | Durable workbench responsibility | Guided actions |
| --- | --- | --- |
| Overview | Project ontology status and navigation | None |
| Objects | Live object instances, states, and activity | Manual object creation when requested |
| Actions | Action type inventory, effects, and execution policy | New action type |
| Automations | Operational trigger inventory, enabled state, run history, and failures | New automation |
| Schema | Entity types, relationship types, properties, and their inspectors | New entity or relationship type |
| Validate | Current schema and runtime contract issues | None |
| Extraction | Document and DataTable sources and contracts, extracted entities, and their execution history | New document or DataTable extraction and source contract configuration |
| Curation | Fact, held-extraction, unbound-type, revision, and adjudication queues | Promote an unbound type |
| Resolution | Saved matching setup, name rules, run history and monitor, and decision queue in separate durable tabs | New resolution run or edit matching setup |
| Library | Snapshots, import/export, and governed migrations | Import or migration setup |

DataTable ontology mappings follow the same contract wherever they appear.
Ontology Studio, DataTable asset info, and transform output inspectors render
the shared mapping workbench; `New mapping` and `Edit` open the shared guided
flow. Mapping versions, activation state, materialization progress, failure,
and cancellation stay visible in the workbench.

The same persisted object is never edited from two adjacent sections. Cross-section controls navigate to the owning workbench instead of rendering a second editor.

## Deep-link contract

Standalone links use the Ontology Studio workspace route and select a workbench location with query parameters:

```text
/projects/{project_id}/ontology-studio/{workspace_id}
  ?section={section}
  &tab={tab}
  &entity_type={entity_type}
  &relationship_type={relationship_type}
  &action_type={action_type}
  &contract_id={contract_id}
  &mapping_id={mapping_id}
  &run_id={run_id}
  &source_asset_kind={kind}
  &source_asset_id={id}
```

Only parameters owned by the selected section are required. A section must ignore unrelated parameters and must fall back to a valid workbench state when a referenced object is unavailable.

Agent mutations emit a structured action receipt. A receipt contains a human-readable summary, the saved object or run identifiers, and a target built from this contract. The UI renders the receipt outside the collapsible tool log so an operator can inspect what changed without trusting assistant prose.

## Resolution language

Resolution surfaces name the actual runtime path:

- exact identifiers and saved deterministic decisions;
- Fellegi–Sunter scoring formula;
- a named configured resolution model;
- Codex adjudication for bounded ambiguous candidates.

`Splink` is not used as a generic product label. A configured model is selected
by its project Model Asset identity, not by a URL or free-form model name. The
walkthrough offers it only when the selected branch has an approved version,
active release, ready deployment, and approved model card whose served model
identity and render version match the scorer process. The saved resolution
contract pins that complete governed identity. Missing or inconsistent model
infrastructure is displayed as unavailable and cannot be selected.

## Extraction ownership

Extraction is the user-facing umbrella for producing ontology entities from
source data. The guided flow branches by source type:

- Documents and prose configure a document extraction scope and runtime.
- DataTable rows configure identity, properties, relationships, and
  survivorship before materialization.

The Extraction workbench owns source coverage, extraction contracts, document
batches, table materializations, extracted entities, progress, failures, and
cancellation. Resolution owns only matching setup, resolution runs, and its
decision queue. There is no separate global Runs workbench duplicating either
workflow.

Resolution uses stable `Setup`, `Name rules`, `Runs`, and `Decisions` tabs.
Setup summarizes the active versioned contract, Name rules owns deterministic
set decisions, Runs owns progress/history, and Decisions owns the review queue.
Operators can start a resolution run from either Runs or Decisions so reviewing
the queue does not require a tab round trip. These surfaces do not share a split
pane.

Source contract buttons open the shared configuration walkthrough. The source
inspector remains a read-only operational summary; it never embeds the full
contract editor. DataTable mapping buttons use the shared tabular mapping
walkthrough in Ontology Studio, asset information, and transform workbenches.

Source details and selected records throughout Schema, Extraction, Curation, Library, and Operate's Objects workbench use the shared Inspector modal. These centered, bounded dialogs keep the collection mounted underneath and scroll their contents internally. Escape, the close control, and clicking outside dismiss the modal and return focus to the selected record. Runtime refreshes preserve an open object detail; refreshing after dismissal does not reopen it.
Background refreshes preserve visible rows, run details, editor steps, and unsaved
selections. Type selectors keep bulk actions visible inside the available height.

Document runs display persisted extraction progress between model calls. Extracted
records, records matched to declared types, and canonical entities written are
separate counts. An unbound record is retained for vocabulary review; binding or
promoting its type does not materialize the earlier record. Run extraction again
after reviewing types and completing the source contract to create those entities.

Document extraction is opt-in. Preview, run creation, queued work, and the document
materializer admit only enabled, ready contracts. Missing, disabled, or incomplete
contracts do not authorize a model call or removal of existing source outputs.
An empty scope creates no extraction batch. Every admitted run stores the compiled
contract snapshot alongside its progress and output counts.

Object and relationship scopes explicitly choose selected types or unbounded
extraction. Empty selected-type lists and legacy empty lists without an explicit
unbounded choice remain incomplete. Unbounded extraction may discover undeclared
types, whose records stay in review until the vocabulary is resolved. Existing
records are retained; configuring a contract does not automatically replay them.

For selected-type document contracts, extraction receives the exact selected type
names, descriptions, properties, and relationship endpoint constraints. Structured
responses restrict entity types and predicates to those names. Each chunk uses the
same selected definitions; the complete prompt is recorded in its teacher trace
under the scoped prompt version. Binding and source-scope checks still run before
canonical graph writes. Unbounded extraction retains the general extraction prompt.
