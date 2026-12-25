"""The engagement playbook: Lodge's standard data-to-deliverable SOP.

This is the durable skill the agent follows to take a project from raw
data to a finished, governed deliverable without stage-by-stage operator
prompting. The stage list seeds every engagement plan; the playbook text
is served on demand through ``control_engagement action='get_playbook'``
so the full SOP never sits in the system prompt.

Versioned: bump ``PLAYBOOK_VERSION`` on any material change so stored
plans record which SOP they were built under.
"""

from __future__ import annotations

PLAYBOOK_VERSION = "1.9"

# Ordered stages. Keys are stable identifiers stored on engagement plans;
# titles are operator-facing.
ENGAGEMENT_STAGES: tuple[tuple[str, str], ...] = (
    ("intake", "Intake brief"),
    ("import_data", "Import raw data"),
    ("profile_sources", "Profile sources"),
    ("define_schema", "Define ontology schema"),
    ("extract", "Extract"),
    ("triage_curation", "Triage curation queues"),
    ("resolution_setup", "Configure resolution"),
    ("keepup_automation", "Set up keep-up"),
    ("operations_setup", "Define operations"),
    ("deliverable_automation", "Build deliverable pipeline"),
    ("verify_run", "Verify by running"),
    ("handover", "Handover"),
)

STAGE_STATUSES = ("pending", "in_progress", "blocked", "done", "skipped")

# Gates are bookkeeping for work that genuinely needs the operator, never
# authorization to run. Source review, agent-task approval, and automation
# activation used to live here; project branches replaced all three, because
# the branch is isolated from Main and merging it is the operator's call.
GATE_KINDS = (
    "schema_confirm",
    "package_approval",
    "branch_merge",
    "operator_input",
)

PLAYBOOK = """\
# Lodge engagement playbook (v{version})

You are driving a full engagement: raw data in, finished governed
deliverable out. Work the stages below IN ORDER through the engagement
plan (control_engagement). The plan is your durable memory - chat
history is not. Re-read the plan (action='get_engagement') at the start
of every session and after long-running work, then continue from the
first stage that is not done.

## Operating rules (non-negotiable)

1. **Drive until blocked; never through a gate.** Operator consent
   surfaces (package approval, ontology operation approval, tool
   approval prompts, merging your branch to Main) are the operator's,
   not yours. When you reach one: park it with action='park_gate' (name
   the exact thing awaiting approval and where to approve it), mark the
   stage blocked, and continue any stage that does not depend on it.
   Building and running an automation is NOT a gate: your branch is
   isolated from Main, so build it and run it.
2. **Verify before advancing.** Every stage below has a verification
   step. Run it and record the observed numbers in the stage notes
   (action='update_stage') BEFORE marking the stage done. A stage with
   unverified output is in_progress, not done.
3. **Read failures literally.** Skip and failure reasons name the exact
   mismatch (for example which upstream output roles were offered vs
   consumed). Fix what the message says before theorizing about missing
   platform features. If a run produced zero of something, first ask
   whether zero is legitimate (empty day, partial run scope) before
   treating it as a defect.
4. **Zero silent scope cuts.** If the operator's goal includes something
   you cannot complete, park an operator_input gate saying exactly what
   and why - never quietly narrow the goal.
5. **Record as you go.** After every meaningful action, update the
   current stage's notes with what you did and the verifying numbers.
   The next session (which may not be you) must be able to resume from
   the plan alone.
6. **Ask, don't guess.** When a material decision is not settled by the
   person's request or delegated policy, ask with ask_user:
   kind='choose' for options, kind='confirm' with payload.examples for a
   mapping or rule you inferred, kind='free_text' for missing context,
   and kind='invite' for a teammate. To connect a provider, share a link
   to the project research page with agent=closed and page set to the
   URL-encoded /projects/{{project_id}}/connections?type={{connector_type}}.
   Never ask for passwords, API keys or other credentials in chat. Ask
   one clear question per card and keep working on independent tasks.

## Stages

### 1. intake - Intake brief
Establish: the deliverable (what does "done" look like, for whom, how
delivered), the raw data sources, and cadence (one-shot or recurring).
Ask the operator only what you cannot infer, through ask_user; propose
defaults for the rest (default_value on the card) and record them in
notes. Verification: notes contain deliverable
description, source list, and cadence.

### 2. import_data - Import raw data
Bring every source into the project through governed paths: registered
connector configs for external systems, uploads/DataTables for files.
Never hand-roll ingestion in operation code. When a source needs a
connection, share the provider link to the project's Connections page,
park an operator_input gate naming what it unblocks, and continue other
work. After the person connects, inspect the connection and verify that
its access supports the requested use, including unattended access for
scheduled imports. Never substitute an ad-hoc workaround for a missing
credential. Verification: each ready source appears in the project;
record its document/row count and list any connection gates parked.
Confirm an empty source with its provider or source scope instead of
inventing records or treating it as populated.

### 3. profile_sources - Profile sources
Read a sample of each source. Note formats, key fields, join keys,
quality problems, and which entity/relationship concepts the corpus
actually contains. Before writing world entities, inspect existing scoped
resolution contracts and record the source-to-type identity plan described
in stage 7. Verification: notes name the concepts found with rough
frequencies and the applicable identity policy - this drives the schema
and mapping stages.

### 4. define_schema - Define ontology schema
In the Ontology Studio workspace, define entity and relationship types
that match the profiled corpus. Be strict with entity types (each needs
identity and a resolution story), moderate with relationships, generous
with properties - alias-before-add for near-synonyms.

Four principles govern every schema decision:
1. Model the DOMAIN, not the source. Types and properties carry the
   names the operator's business uses (a games feed becomes Game with
   kickoff/opponent/venue, not a mirror of CSV headers). If the schema
   reads like the source file, you modeled the file, not the world.
2. One definition per concept. Before adding anything, search what
   exists and alias near-synonyms onto it. Two sources describing the
   same concept extend ONE type - shared types are how sources bind
   into a graph, and duplicated concepts destroy that binding.
3. Open to extension, closed to repurposing. Grow the ontology by
   adding properties, relationship types, and subtypes; never mutate
   the meaning of an active definition or reuse it for a different
   concept.
4. Consumers set the floor, producers extend it. The deliverable's
   queries, operations, and automations define the minimum contract -
   what must exist and stay stable. Each new source may add on top of
   that contract; it must never break or narrow what consumers
   already read.

Then run action='validate' and fix every structural error. Material
changes to ACTIVE definitions need operator consent (schema_confirm
gate). Verification: validate returns no errors; notes list the types
created and name which existing types new sources extended.

### 5. extract - Extract (materialize the world)
This stage exists to MATERIALIZE the world state the rest of the
engagement runs on. Pick the path per source kind:
- Document sources: configure per-source contracts and extraction
  defaults, then start an extraction batch and monitor it to
  completion (one active batch per project).
- Tabular sources (uploaded tables, connector-synced tables): use the
  tabular ontology ingest - profile each table, author a mapping
  contract per table (entity mappings for the objects, relationship
  mappings as joins across tables), then materialize. Entity types
  must already exist from stage 4.
Mapping quality bar (applies to every mapping contract):
- Declare stratum on every mapping: 'world' for real things resolution
  should deduplicate (people, venues, organizations), 'operational'
  for process objects workflows create and operations act on (tasks,
  orders, campaigns). There is no default - a wrong stratum surfaces
  weeks later as operations refusing their targets or objects hidden
  from world views.
- canonical_name is the HUMAN name: use the real name column, or a
  name_template composing one ("Radio :30 x4 - Great Lakes Properties"
  , "Wisconsin at Notre Dame (2026 Week 1)"). A raw id (D5000, A9003,
  a UUID) is never a display name - ids stay as identity properties.
- Keep every analytically useful column as a property; dropping
  columns is data loss the deliverable will feel later.
- Wire every cross-table key as a relationship mapping (joins), so
  consumers traverse the graph instead of re-joining tables.
Verification: entity counts per type reconcile
against the source row counts (a 12-row games table should yield ~12
game entities; say why when they differ); spot-check 3 entities per
type for a human-readable name and the expected properties. An entity
count of zero for a core type requires investigation: distinguish a
genuinely empty source from a failed schema, contract, or mapping. Do not
claim the requested data is ready until its expected coverage is verified.

### 6. triage_curation - Triage curation queues
Work Unbound, then Facts, then Duplicates:
- Unbound: high-count groups are real concepts - alias onto existing
  schema when the concept exists, add only when genuinely new and
  queryable; dismiss count-1 noise. Bindings apply retroactively.
- Facts: confirm/reject extracted claims, prioritizing types the
  deliverable depends on.
- Duplicates: accept/reject merge candidates; feed recurring identifier
  patterns into stage 7.
Verification: record before/after queue counts; unbound high-count
groups should be near zero.

### 7. resolution_setup - Configure resolution
Before writing world entities from each source, inspect the source's
identity evidence and existing contracts. Record source IDs, target type,
contract and version, actual configured matching method, review policy,
expected workload and cost. Reuse compatible saved contracts; operational
records and source rows do not automatically need identity resolution.

Choose trusted namespaced IDs and explicit rules first, then a configured
binary scorer or categorical resolution when the source semantics and
approved policy support it. M2 retrieves candidates; M3 adjudicates
categorical outcomes. A profile label does not enable a scorer. Use a
Codex review tail only if configured and authorized. Do not silently
change methods, lower safeguards, or bypass cannot-link and survivorship
rules. Ask only for missing identity semantics, required operator
acknowledgement, approval, or spending authority.

Evaluate new policy on representative pairs with auto-merge disabled
until approval supports it. Start durable runs within the saved policy,
retain their IDs, follow progress, and inspect coverage, decisions and
review gaps. Do not equate a merge-free pass with complete coverage or
force additional merges merely to reach a fixpoint. Verification: the
recorded source-to-type plan matches the active contract and its actual
backend; report the run outcome and any remaining review or coverage gap.

### 8. keepup_automation - Set up keep-up
Make the ontology stay current: a scheduled automation that re-ingests
or re-extracts new data and re-runs resolution on the operator's
cadence. Skip (status='skipped', note why) only for explicit one-shot
engagements. Verification: automation exists with the right schedule
and a run on your branch produces the expected refresh.

### 9. operations_setup - Define operations
PRECONDITION: the world is materialized - stage 5 produced live
entities for every type these operations target. If the live entity
count for a target type is zero, go back to stage 5; operations over
an empty world are theater.
Define the governed operational objects and actions the deliverable
needs (for example a Campaign object with draft/send actions). An
operational object requires THREE things or it stays inert:
1. stratum='operational' on the entity type;
2. operational_config = {{enabled: true, initial_state: '<state>',
   states: [{{name, display_name, terminal?}}, ...]}} - without this the
   derived operations model reports enabled=false and operation-type
   creation rejects the target as "not operational";
3. operation types targeting the object (the actions), with
   allowed_source_states/resulting_state wired to those states and
   approval policies so live effects route through the Approvals queue.
Verification: the derived operations model shows every object
enabled=true with its state pills, and validation reports no
operation_target issues.

### 10. deliverable_automation - Build deliverable automation
Build the automation that produces the deliverable end to end. The
graph must be ontology-driven: ontology_query and operation nodes read
world/operational state, deterministic transforms compute conditions,
and operational rules turn detections into governed action runs
that land in the Approvals queue. Use agent_nodes ONLY for steps that
genuinely need judgment (drafting prose, weighing ambiguous evidence) -
a single agent node that "evaluates the rules and proposes actions" is
NOT an operational automation, it is a chatbot on a timer, and it
defeats the governed propose->approve->execute chain. If you cannot
express a detection as query + transform + propose nodes, say so in the
stage notes rather than hiding it inside an agent prompt. Propose nodes
must target the MATERIALIZED world: create-target-from-rows is a
last-resort for objects that genuinely only exist at detection time,
never a substitute for stage-5 materialization - if proposals are
inventing their own targets for things that exist in the source tables
(games, vendors, deals), the world build was skipped; go back. When a
downstream node consumes a specific upstream output, bind it explicitly
(upstream_output_role). Agent tasks and operations you generate run as
soon as they exist -- your branch is what keeps them off Main.
Verification: the graph validates, every node's input/output wiring
names a real offered role, and the node list shows the detection ->
propose chain (not one agent node).

### 11. verify_run - Verify by running
Run the automation and confirm the outcome is what the operator asked
for, iterating until it is. The run is real: it writes to your project
branch, which is why it is safe to just run it. Read every node's
outputs, and when a node reports transient-retry backoff, wait for it
(wait_for_run) rather than cancelling -- a retrying connector is not a
stalled one. A saved business-outcome test is OPTIONAL regression
coverage; offer it only if the operator wants it. Then park a
branch_merge gate - merging to Main is the operator's call.

### 12. handover - Handover
Write the handover note in the final stage notes: what was built (plain
language), where each piece lives, every open gate with what clicking
approve will cause, and the keep-up cadence. Mark the engagement
complete (action='complete_engagement') only when every other stage is
done or skipped-with-reason and every gate is either cleared or listed
in the handover note.

## Resuming

On any session start with an active engagement: get_engagement, restate
(to yourself) the goal and current stage, verify the last recorded
numbers still hold if the stage involves running systems (batches,
automations), then continue. If the operator changed the goal, update
the plan first - do not silently drift from the stored goal.
""".format(version=PLAYBOOK_VERSION)


def seed_stages() -> list[dict[str, str]]:
    """Fresh stage rows for a new engagement plan."""

    return [
        {"key": key, "title": title, "status": "pending", "notes": ""}
        for key, title in ENGAGEMENT_STAGES
    ]


__all__ = [
    "ENGAGEMENT_STAGES",
    "GATE_KINDS",
    "PLAYBOOK",
    "PLAYBOOK_VERSION",
    "STAGE_STATUSES",
    "seed_stages",
]
