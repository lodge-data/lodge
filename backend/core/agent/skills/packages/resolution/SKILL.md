# Skill: Source-aware entity resolution

Choose and execute identity policy for each source's world entities. Reuse the
project's existing contracts, identifiers, rules and decisions. This playbook
also applies before ingestion or materialization, not only after duplicates
have accumulated.

A contract governs an entity type in its tenant, project and branch. A new
source does not automatically need another contract or another entity type.
Operational workflow objects and source-table rows are not automatically
real-world identities; record a reason when they need no identity resolution.

## 1. Inspect sources and reuse policy

Read each source's schema and representative records, including missing values,
conflicting identifiers and contextual variants. Keep source asset IDs and row
locators. Establish record counts and the target entity types from actual data.

Use `control_ontology_workspace` with `action="list_resolution_contracts"` to
inspect active contracts and the options available to this caller. Check prior
work with `query_ontology_workspace` `action="list_resolution_runs"`. Inspect an
applicable contract's ID/version, strategy, actual backend configuration,
identifier namespaces, cannot-link rules, survivorship, review and application
policy before changing it. A display/profile label is not execution evidence.

Record this source plan before writing world entities:

- source asset/table IDs and scope;
- target entity type and its real-world identity, distinct from a source row;
- existing contract ID/version, or why a new/changed contract is needed;
- authoritative IDs/composite keys and the remaining ambiguity;
- actual matching method and its required configuration/model availability;
- cannot-link, survivorship, review/fallback and auto-application policy;
- record count, expected candidate coverage and bounded compute cost.

Different source shapes may feed one type. Reuse compatible policy; if their
identity semantics conflict, resolve that conflict explicitly rather than
silently changing the type's policy for every source. Stay within existing
approved delegation. Ask only for genuinely missing identity semantics,
operator acknowledgement, approval or spending authority.

## 2. Choose the cheapest correct matching method

### Authoritative IDs and saved rules first

Use trusted namespaced identifiers and explicit composite identity before
probabilistic matching. Verify whether each identifier is globally meaningful,
source-local, reusable or unreliable. Equal row numbers from different sources
are not the same identity. Different trustworthy IDs and other incompatible
facts belong in cannot-link policy, not a threshold adjustment.

### Composite keys: deterministic identity from several values

A composite key merges entities whose values agree on every component. A
contract holds its keys in `composite_key_config`:

```json
{"keys": [{"name": "email_and_name", "scope": "project",
  "components": [{"kind": "identifier", "namespace": "email"},
                 {"kind": "property", "path": "full_name"}]}]}
```

- Component kinds: `identifier` (needs `namespace`), `property` (needs `path`,
  a dotted string or list of keys into entity properties), `source_locator`
  (needs `path` into the row locator), `source_asset_kind`, `source_asset_id`,
  `source_materialization_id`, `related_entity` (needs `relationship_type`:
  the one record this entity links to). A property value is compared trimmed and
  exactly, so normalize case and format in the transform first. An entity
  missing any component value is left out of that key.
- Use `related_entity` when records spell their own name differently in each
  table but link to the same thing, such as two athlete records linked to one
  person. Add the component that separates several records of one thing (sport,
  season), or they all merge.
  One per key, at most four such keys, only on a contract
  for one entity type (not `*`), and only on a relationship type the project
  defines.
- Phone numbers belong in the built-in `phone` identifier namespace (aliases
  `phone_number`, `mobile`, `mobile_phone`, `cell`, `cell_phone`). It stores
  E.164 form, so differently formatted numbers match without a cleanup
  transform.
- `scope: "project"` matches across every source. Use it when the value means
  the same entity in every table (email, national ID, name plus birth date).
- `scope: "source_asset"` matches only within one table; Lodge adds
  `source_asset_id` to the key. Use it for row IDs that repeat between tables.
- Omitted scope is `project`, unless a component is `source_asset_id`,
  `source_materialization_id` or `source_locator`. State it anyway, so the
  contract says what you decided.

Tabular mappings compile their own keys from
`identity_resolution.composite_keys` (`columns` plus `scope`). Those default
to `source_asset` because identity columns are usually row IDs. When one entity
type is fed by several tables and the same entity appears in more than one,
per-table keys cannot link them: give the shared key `scope: "project"` in each
mapping, or declare one project-scoped key on the contract. Keys declared on
the contract survive re-materialization; keys a mapping compiled are rebuilt
from the mapping each time. An update replaces the whole `keys` list, so read
the contract and send back every key you keep.

After the run, read the warnings in `get_resolution_run_detail` (MCP
`get_resolution_run` `warnings`). A warning that keys match only within one
source while the type spans several sources means those keys could never link
your cross-source duplicates; zero composite-key merges there is not evidence
that none exist. A rejected key's error names the field at fault and the
expected shape. Full reference: `docs/architecture/entity-resolution-runtime.md`, Composite
keys.

Inspect name groups with `get_resolution_name_rule_report`. Frequency is a
cost signal, not proof that every occurrence denotes the same entity. Read
several contexts before ruling a group. An acronym, common surname or generic
label can have several referents; containment is not identity.

Apply supported decisions through `apply_resolution_name_rules`, batching
related changes into one contract version. Include the actual entity/document
`source_refs` that justify them. Use `adjudicate` for ambiguous names instead
of forcing `same_entity`. Rules affect subsequent runs, not completed history.

### Fellegi-Sunter for genuinely binary structured matching

Clean, consistently populated comparison fields can suit Fellegi-Sunter (FS):
confident same-entity or distinct decisions, with uncertain pairs deferred.
It cannot express either specialization direction. A parent and its narrower
facet can agree on every configured field; similarity does not make them one
entity.

Before recommending FS, inspect the **actual** `binary_fs_scorer` configuration:
its enabled state, comparison fields, required comparisons, thresholds,
representative match/non-match calibration, uncertain-pair routing and explicit
`acknowledged_binary_entity_type`. Selecting a profile labelled Fellegi-Sunter
alone does not activate or verify that lane.

A lane that applies its verdicts (`decisions: "apply"`, the default) merges and
cannot-links without review, so it needs the operator's binary acknowledgement.
The agent cannot author that or assert binary semantics on the operator's
behalf. Reuse an already admitted configuration when it fits, or present the
evidence and the missing acknowledgement to an authorized operator.

The agent may enable FS with `decisions: "propose"`. Every FS verdict then
becomes a review item carrying its lean ("binary FS proposes same_entity"), so
FS only orders the queue: likely matches first, likely non-matches last.
Nothing it says merges or cannot-links, and no acknowledgement is needed. Use
it to make a review queue faster to work, especially with no model available.

Pairs FS leaves undecided, including names that differ only by a typo, always
go to M3 or the LLM judge, under any `review_mode`; they reach review only when
no adjudicator exists. The former `undecided_pairs` setting is no longer read.

### People decide every pair: `pair_review: "all"`

Setting `metadata_json.pair_review` to `"all"` keeps blocking (identifiers,
name similarity, M2 embeddings) and sends every candidate pair to review. No
M3, LLM judge or FS lane scores anything, so nothing merges by itself; the
agent may set it. It suits small, messy sources where nicknames and partial
overlaps need judgment. The run reports the `human_review` engine.

With no M3 and no configured judge, a run no longer refuses: pairs no model
could decide land in review under the `human_review` backend. Report that the
run degraded to human review and how many pairs are waiting. A pinned model
that is unavailable still holds the run.

### M2 retrieves candidates; M3 decides categorical relationships

M2 is the entity embedding encoder used by the ANN candidate-retrieval lane.
Embedding distance retrieves potentially relevant pairs; it does not authorize
an identity merge. It is not the document-chunk embedding service.

M3 is the contextual categorical scorer. It distinguishes `same_entity`,
`distinct`, both specialization directions and `insufficient_context`. Prefer
this semantic lane for messy/contextual sources or types where specialization
matters, after identifiers and rules have removed the easy work.

Choose only a ready, approved model exposed by the project's resolution options.
Use `control_ontology_workspace` `action="list_platform_models"` to discover
shared publications. Check role, certification eligibility, actual availability,
unavailable reason and permitted serving profiles. Catalogue visibility grants
no compute. Within existing model permissions, policy and budget, explicitly use
`action="bind_platform_model"` with a returned publication and serving profile,
then refresh `list_resolution_contracts` and select the returned local Model
Asset. Binding creates project/branch pins; it does not create a policy or
budget. `make_default_encoder` defaults to false; use true only for an explicitly
chosen first M2 encoder. Binding cannot replace an existing default, and M3
cannot be the default encoder. Project agents cannot qualify or publish global
models. An unavailable publication remains a hold with its recorded reason.
Use the configured Model Asset selection/pins, including version, deployment,
model card and render contract; do not substitute an endpoint or strip a pin to
make a run start. An unavailable model is a hold or review condition, not proof
that deterministic matching is sufficient.

### The LLM judge only as an explicitly configured, affordable uncertain-tail judge

The LLM judge is an LLM adjudicator, not M2 or M3. It runs GPT-6 Luna (or the
contract's `llm_judge_model`) on an API-billed provider, metered to the
project's tenant, so its calls cost money. Use it only when the saved
contract explicitly configures that review/fallback path and the remaining
candidate volume and cost fit approved spending. A sample's cheap call does
not authorize a full-corpus LLM sweep. Do not select another generative
provider, silently enable LLM review, or replace failed M3 with custom calls.

A pinned-model, authorization, source, quota or provider failure must remain
visible. Preserve the failed/held job and follow its supported resume/retry or
review path. Never switch to `deterministic_only`, widen thresholds, remove
cannot-link rules or create a custom transform to conceal the failure.

## 3. Keep normalization separate from identity resolution

Normalization transforms may clean comparison values, standardize types and
preserve original source values. Materialize through the existing mapping and
source-row provenance path. Do not implement custom fuzzy matching,
deduplication or identity merges in a transform/Python loop to bypass the saved
contract, review decisions, lineage or cannot-link/survivorship policy.

Never match identities across sources in a transform either. A join on names,
first names, initials or nicknames, or an alias list, is a guess made outside
review. Materialize each source's own label or account as its own record,
linked where the source links it, and let the contract propose the candidates.
People accept or reject them, and those decisions hold on every later sync.
When a source uses initials or first names ("LM", "Adrian"), add the
`name_abbreviation` blocking rule so those labels are paired with full names.

When no applicable contract exists, use `control_ontology_workspace`
`action="configure_resolution"` within delegated authority. Preserve omitted
fields and operator-configured endpoints; never overwrite the contract with
hand-restated defaults. Do not enable a disabled strategy merely because it
exists, or treat a disabled/no-op run as successful resolution.

## 4. Size and prepare the actual workload

Use this progression, with measured counts and explicit gaps:

1. Source record counts and relevant existing entity counts.
2. Blocking estimates/observations, candidate count and coverage.
3. Bounded scoring frontier, batches, checkpoints and estimated cost.
4. Review/application volume and resumable run control.

Do not assume an all-pairs comparison, guess a safe frontier from record count,
or extrapolate sample cost without candidate coverage. Large repeated-name
groups need evidence-based rules, not an unbounded model fan-out.

Prepare current M2 vectors **when the selected contract uses ANN**. Use
`control_ontology_workspace` `action="reconcile_entity_embeddings"` after
relevant entity changes, once. Read
`action="list_embedding_reconcile_runs"` for current progress and use
`action="cancel_embedding_reconcile"` when continuing is wrong. Do not start
resolution against missing/stale vectors and call the result complete.

Leave blocking knobs unchanged unless the user requested a change or actual
run evidence justifies one. Changing a key must not wipe the rest of the
operator's config. Diagnose coverage before tuning:

- `embedding_max_distance` affects candidate recall.
- `embedding_frontier_k` bounds emitted candidate pairs per entity, so it is the
  expensive adjudication-work dial. Estimate that frontier before model cost.
- `embedding_top_k` bounds the cheap ANN reservoir the frontier is drawn from;
  it is not the M3 cost dial. Saturation is a coverage signal; shrinking the
  reservoir can lose candidates or require more passes without reducing the
  per-pass adjudication frontier.
- `max_block_size` can exclude oversized groups; inspect `oversized_blocks`.
- `max_candidate_pairs` bounds scoring batches; lowering it does not itself
  bound the total cost across blocking shards.

Verify actual scorer readiness/configuration before submitting paid work.
Labels such as `structured_probabilistic` or a green preparation step alone do
not prove FS, M3 or the requested fallback is configured and runnable.

## 5. Run durable work once and inspect its result

Start through `control_ontology_workspace` `action="start_resolution_run"`.
Use `apply_auto_merge=False` when validating new matching/application policy;
reuse existing approved automatic policy within its delegated scope. Persist
the run ID and keep progress, cancellation and checkpoint/resume available.

Check once that the run left `queued` without an immediate failure. For
resolution work that outlasts the turn, park with `await_background_work` using
the run ID rather than polling to completion. A failure or cancellation wakes
you too. `run_to_convergence` executes repeat passes and activates merging
revisions; it is not evidence that every source or candidate was covered.

Read `query_ontology_workspace` `action="get_resolution_run_detail"` and inspect
actual `scoring_backend`, candidate/decision counts, source coverage and gaps:

- `activation_gate_blocked`: completed scoring may have applied no merges.
- `embedding_ann_blind_entities`: entities missed semantic candidate retrieval.
- `oversized_blocks` and saturation: candidate coverage may be incomplete.
- `sql_deterministic` or skipped probabilistic scoring: not proof that a
  requested FS/M3/LLM lane actually ran.
- `probabilistic_fs`: genuine binary adjudication for the pairs it decided,
  not proof that specialization or every uncertain pair was adjudicated.

Read the uncertain review band with `action="list_resolution_decisions"` and
`status="proposed"`, then inspect representative merged clusters and
non-identical-name matches. Check surviving facts against source evidence.
Report the exact contract version, actual backend, reviewed evidence and
remaining gaps. A completed run or a large decision count alone is not a
verified resolution outcome.
