# Data access: who sees which records

Roles answer **what a person may do** (see `authorization.md`). This document
covers the other half: **which data a person may see**, for every kind of asset
and every row inside it. People are limited by configuration alone. No customer
needs custom code, and the database enforces every read that lives in Postgres.

The rest of this document is the design. Where it replaces something that exists
today, the section names what is replaced.

For delegated marking administration, see [Marking operators](marking-operators.md).

## Goals

1. **One model for every asset kind.** Entities, relationships, properties, data
   table rows and columns, documents, files, videos, spreadsheets, transforms,
   pipelines, models, and apps follow the same rules.
2. **Configuration, not code.** An administrator states rules such as "Quality
   documents are visible to the Quality department" or "a parent sees what their
   child sees". Lodge applies them to existing and future data.
3. **The database enforces it.** Postgres row-level security filters every
   policed table for the person the transaction runs as. A route that forgets a
   check cannot leak a row. Data stored outside Postgres goes through one reader
   that applies the same rules, and nothing else is allowed to read it.
4. **Restrictions follow the data.** Anything derived from a restricted source
   carries its restriction until someone with authority removes it.
5. **Apps show each viewer their own data.** A published app runs as the person
   viewing it, including outside people such as patients and relatives.
6. **Every decision is explainable.** For any person and any record, Lodge can
   show whether the person sees it and which rule decided.
7. **Useful aggregates without exposing individuals.** A viewer can calculate
   over records they may read, or see an explicitly approved benchmark over
   restricted records. Permission to see a benchmark never grants access to its
   inputs.

## Concepts

### Dimensions and keys

A **dimension** is a way an organization divides its data. Each one has a kind.

- **Scope dimensions** divide data into areas: `department`, `site`,
  `region`, `patient`, `customer`. Their values are **scope keys**, such as
  `department:quality` or `patient:7f3a…`.
- **Markings** label sensitivity: `pii`, `contract_terms`, `internal_only`,
  `export_controlled`. Each marking is one key.

A record carries a set of scope keys and a set of markings. A person holds a set
of keys and a set of clearances. The person sees the record when both hold:

- **Scope:** for every scope dimension the record carries, the person holds at
  least one of the record's keys in that dimension. Keys in one dimension are
  alternatives, and different dimensions must all be satisfied. A document
  scoped `department:quality, site:toledo` is visible to Toledo's quality team,
  and not to Toledo's assembly team or to Detroit's quality team.
- **Markings:** the person is cleared for every marking on the record.

A record with no scope keys and no markings is open to everyone who can read the
project, as every record is today.

A person may also hold a **whole dimension**, such as an executive who sees every
department. That satisfies the dimension for any record.

### Sealed markings

A marking key can be sealed when it is created. Its sealed mode is immutable;
scope keys cannot be sealed. Once a trusted classification applies a sealed
marking to an asset, field or operation, an independent requirement retains it
even if the original rule changes, stops matching or is withdrawn.

Removing that retained requirement needs two distinct authenticated people with
current removal authority for the marking. Each approves the exact source
version and evidence digest and records a reason. Repeating one person's
approval does not count twice. An administrator has no marking-authority bypass.
The second approval queues a normal governance job with persisted progress,
cancel and retry. Publication checks both people's current authority, their
unwithdrawn approvals, the source version and the worker's exact lease again.
Changed content or approval evidence requires a fresh review.

Removal changes only that retained live requirement. Other active rules and
independent restrictions remain effective, and saved history retains its
captured requirements. Deleting and recreating an asset with the same identity
cannot discard an active seal. Original approvals and removal outcomes remain
private audit evidence.

### Tenant access vocabulary

Dimensions belong to the tenant, not to a project. The scopes and markings that
rules and grants are written in form one vocabulary for the organization, and
projects take part in it by name.

Every dimension is stored under a project-qualified key, `<project id>/<name>`.
A project keeps using its own name: the admin API returns that name in `key`,
rules written in the project refer to it, and the project never sees the
qualified form. Two projects can each have a dimension named `pii` without
colliding, because their stored keys differ.

A **tenant-wide dimension** is stored under a plain tenant key and is shared by
name across the organization. Every project that uses it sees the same dimension,
the same keys and the same authorities. The dimension list shows how many
projects use each dimension, and the tenant key of tenant-wide ones. The
`GET /admin/access/vocabulary/dimensions` endpoint lists every dimension of the
tenant with the projects that use it and the name each one gives it. It needs
`access.rules.read`.

A newly created dimension is private to its project by default. The create
walkthrough asks whether the dimension is for only this project or for the whole
organization, and the API takes the same choice as `tenant_wide`, which defaults
to `false`. Private is the default for two reasons. A private dimension cannot
collide with a name another project already uses, and creating one changes
nothing about the rules and grants of any other project.

#### Combining dimensions

Two projects often end up with dimensions that mean the same thing under
different names, such as `department` and `dept`. An administrator combines them
from the Dimensions workbench ("Combine dimensions") or with
`POST /admin/access/vocabulary/unify`, which needs `access.rules.write`. The
request names the dimension to keep (`survivor_id`), the dimensions to merge into
it (`merged_ids`, 1 to 50), the new tenant key and the combined dimension's name.

- **Compatible dimensions only.** The dimensions must have the same kind (scope
  or marking) and the same case rule. Lodge system dimensions cannot be combined.
  The survivor is kept and re-keyed as a tenant-wide dimension, and the others
  disappear.
- **Union of access.** A person who held any merged key now holds the unified
  key. A record that required any of the merged keys now requires the unified
  key. Nobody loses access. A person who held only one of the merged keys can
  now see records that required any of the others. Keys with the same value merge
  into one key, and repeated grants for the same holder collapse into one.
- **Sealed keys stay sealed.** When two keys with the same value merge and either
  is sealed, the sealed one survives. Its two-person removal rule is unchanged.
- **Rules are rewritten in place.** Rules and grants that name a merged
  dimension are updated to name the unified one. They keep their identity and
  version history, so nothing needs to be re-created.
- **Authority over every project involved.** The caller needs grant, assign and
  remove authority over the dimensions in every project that uses them, and
  removal authority over every sealed key. A project that does not use the
  dimensions but still holds authority over one of them also counts: the request
  is refused until that authority is removed. Without the authority the request is
  refused with a 403 and the reason in `detail`.
- **Nothing is rewritten behind a project's back.** If a project outside the
  combine still has grants, tuples or rules that name a merged dimension or one
  of the keys being replaced, the request is refused with a 409 so that project's
  administrators are included first.
- **In-flight sealed approvals fail closed.** A pending approval to remove a
  sealed key refers to the key that was replaced. After a combine it no longer
  matches and is refused; request the removal again against the unified key.
- **Only the owning project changes a shared dimension.** Once several projects
  use a dimension, renaming or deleting it from a project that merely uses it is
  refused. Do it from the project that administers it.
- **Blocked while access is changing.** The request is refused with a 409 while
  access updates are running or access changes are pending. It is also refused
  while aggregate rules or model serving still name the dimensions. Retry once
  the updates finish or those references are changed.
- **One request, bounded work.** A combine runs in one transaction inside the
  request. On a tenant with 20 projects, 200 dimensions, 200,000 grants and
  2,000,000 cached visibility rows, combining two projects' dimensions takes
  takes about 1 second and five projects' about 2 seconds. Combining one dimension
  across all 20 projects takes about 14 seconds. A combine that runs past 20
  seconds is rolled back whole and refused with a 409 asking for fewer
  dimensions at a time.
- **Available once the release has activated.** During a rolling release the
  tenant vocabulary is prepared before it is active. Until activation finishes,
  combining dimensions and creating organization-wide dimensions are refused with
  a 409, and everything else works.
- **Audited.** A successful combine writes the audit event
  `access.dimensions.unified` with the unification id, the new key, the merged
  dimension ids, the projects involved and the counts below.

The response reports `keys_moved`, `keys_merged`, `tuples_rewritten`,
`grants_collapsed`, `grants_rewritten`, `rules_rewritten` and `visibility_rows`.
The walkthrough shows them in plain language. A combine cannot be undone from the
admin screen.

### Access tuples

Evaluating the rule above per row would cost too much on large tables. Lodge
therefore stores each distinct combination of scope keys and markings once, as an
**access tuple**, and each record stores only its tuple id.

```
access_tuples(id, tenant_id, project_id, scope_requirements jsonb, markings uuid[])
<record>.access_tuple_id uuid NULL      -- NULL means open
principal_visible_tuples(tenant_id, principal_kind, principal_id, tuple_id)
```

Each scope requirement names a dimension and its acceptable keys. Requirements
are stored as a canonical JSON array inside the immutable tuple, and matching
is computed when grants or tuples change. Each requirement accepts any of its
keys, and every requirement must pass. A directly classified record normally
has one requirement per dimension.
Derived records retain separate requirements from their inputs, including
multiple requirements in the same dimension. Combining patient A's record with
patient B's therefore requires access to both; flattening their keys into one
alternative list would incorrectly let either patient read the result.

A project has far fewer distinct tuples than records. Even one tuple per patient
is a few thousand rows. Whether a person sees a tuple is computed once, when the
person's grants or the tuple change, and stored in `principal_visible_tuples`.
Every policy then reduces to the same cheap test:

```sql
access_tuple_id IS NULL
OR access_tuple_id = ANY (ARRAY(
  SELECT tuple_id FROM principal_visible_tuples
  WHERE principal_kind = current_setting('lodge.principal_kind')
    AND principal_id   = current_setting('lodge.principal_id')))
```

The array is built once per statement (an InitPlan, the same shape the tenant
policies already use), and `uuid = ANY(...)` is leakproof and served by a
btree index.

Pins, tags, notes, comments and custom metadata follow their source asset's
current database admission. Hiding an asset hides these references before
listing, counting or bulk mutation. A write-only source restriction prevents
metadata changes while allowing ordinary reads. Pipeline definitions impose
the same boundary on their runs, nodes, versions, triggers and delivery records.

Notification interest never gives access. Dispatch and inbox reads evaluate the
actual recipient's current permissions in the source project's tenant, including
on system worker connections. Because stored notifications can contain previous
field values, their complete source must be readable; a restricted field,
withdrawn clearance, missing source or suspended recipient withholds the payload.

### Where a record's tuple comes from

A record's access requirements combine five sources. Independent restrictions
must all pass; markings accumulate. Each source is configuration, and each
contribution is stored with its source, so the explanation view can name the
rule. Alternatives within one classification must not be confused with
independent restrictions inherited from different sources.

1. **Classification rules** read the record itself:
   - Entities and relationships by type: "patient records get
     `patient:{patient_id}` and `region:{region}`".
   - Data table rows by column: "rows of Work Orders get
     `department:{department}`".
   - Documents and files by metadata or source: "files synced from the HR
     shared drive get `pii`".
   - Constant rules: "every Payroll record is marked `pii`".
2. **Folders.** An asset inherits from the folder it is in. See Folders.
3. **Lineage.** A record derived from a marked source inherits the marking. See
   Lineage.
4. **Direct assignment.** A steward marks one asset or one record by hand.
5. **Relationship rules** add keys from linked records: "a consent form gets the
   scope keys of the patient it is `signed_by`".

Rules and linked-record grants follow relationships the way the graph shows
them. An entity resolution merge archives the merged members and leaves their
relationships where they were stored. A relationship stored on a member
therefore leads to the surviving entity, and a surviving entity keeps the
relationships stored on its members. A relationship between two members of the
same survivor leads nowhere. An entity archived without a merge is not
followed. A change on either side of a merge reclassifies the records that
read across it.

A classification scope can list alternatives. Each alternative is one complete
way in, and a person needs to satisfy only one of them. By default an
alternative needs every key it names, so a source with several values (an
invoice linked to two patient records) requires access to all of them, and a
source that names no key voids the alternative. An alternative with
`"match": "any"` admits on any one of its keys instead, and a source that names
no key contributes nothing. That is how "the clinician of any linked patient, or
the finance key" is written: one `any` alternative listing the related patient
keys, and one alternative holding the constant key. A record whose alternatives
all resolve to no keys is hidden from everyone, including whole-dimension
holders. Changing an alternative's match never counts as a widening edit. Each
record keeps its committed requirement until the new version applies to it, and
copies of those records wait until then.

#### Contribution store

Each source writes its part to `access_requirement_contributions(tenant_id,
project_id, target_kind, target_id, property_name, source_kind, source_id,
tuple_id)`, one row per target and source. `target_id` is the logical asset id,
so branch copies follow it, and an id passed for a physical copy is resolved to
its logical asset. `source_kind` is one of `rule`, `folder`, `direct`, `lineage`
or `relationship`; `history` records requirements inherited by restoring a
saved version. `source_id` names the rule, folder, edge, steward assignment or
saved version, which is how the explanation view identifies each source.
`property_name` is NULL for these whole-asset contributions.

A target's effective requirement is `lodge_combine_access_tuples` over all of
its contributions. It is written to `lodge_private.logical_asset_access` for
copied assets (whose trigger updates every instance) and to the record's
`own_access_tuple_id` otherwise. The record's `access_tuple_id` then follows by
the existing guard trigger. No contributions means the record has no direct
requirement; inherited parent requirements still apply. Migration 0690 imports
existing direct classifications as `direct` contributions with the logical
asset ID as `source_id`, including deleted logical families. Adding or removing
a rule or folder therefore preserves those classifications. Subsequent changes
to direct classifications use the same contribution interface. Restoring a
saved version contributes its captured requirement under `history`, using the
version ID as `source_id`. Withdrawing a folder or rule preserves that history
requirement. Restore still checks the caller can read both the version and
the current asset before making any change.

Sibling features never write `own_access_tuple_id` directly. They replace the
complete set one source contributes, in the transaction that changes the source:

```python
from backend.modules.permissions.data_access.contributions import (
    Contribution, replace_source_contributions,
)

replace_source_contributions(
    session, project_id,
    source_kind="folder",            # rule | folder | direct | lineage | relationship
    source_id=folder_id,
    contributions=[Contribution(AssetKind.DATATABLE, table_id, requirements), ...],
)
```

- The call replaces everything that source contributed before, so removing an
  asset from a folder is a call without it, and withdrawing a folder is an empty
  list. Open requirements contribute nothing.
- Every target touched before or after is recomputed in the same transaction.
  The SQL entry points are `lodge_replace_access_contributions` and
  `lodge_recompute_access_requirement`. Call `recompute_target` when a new
  record is created for a target that already has contributions.
- Separate sources stay separate clauses, so two folders or a folder and a rule
  that both name the same dimension require both.
- Writes need the governance worker's privileged transaction. The request role's
  policies refuse them. The invoker functions cannot elevate the caller or
  access the private logical-asset helpers.

### Where a person's keys come from

**Grant rules** give people keys, whole dimensions and clearances. Grants are
computed into `principal_visible_tuples` and refreshed when any input changes.

- **Role:** everyone with the Section Lead role in a section.
- **Group:** everyone in the Quality group gets `department:quality`. Groups can
  come from SCIM.
- **Sign-in claim:** the identity provider's `department` claim becomes
  `department:{claim}` on every sign-in. Nobody types bindings by hand.
- **Linked record:** a person is linked to the entity that represents them, such
  as their Person or Patient record. A rule then follows relationships from that
  record: "a person linked by `guardian_of` to a patient holds that patient's
  keys", or "a clinician holds the keys of every patient with an
  `assigned_clinician` link to them". Paths are limited to a configured number of
  hops. Grants are recomputed when a relationship on the path changes, so reads
  never walk the graph. A person can be newly linked only to a live record on
  Main: the record picker hides archived and branch-only records, and saving
  one is refused. A link whose record is archived later stays saved and is
  marked on the person's page, with the record that replaced it (the merge
  survivor, or the one live record of the same type holding the same
  identifier) offered as a one-click swap.
- **Direct:** a steward gives one person a key or a clearance.
- **Project permission:** an explicit rule gives keys to people who currently
  hold its selected project permission. Other recipient rules can require that
  permission as an additional condition. Ownership, administrator status and
  role permissions alone supply no keys without a grant rule.

Role rules can select membership in this project or any effective assigned role.
Project membership excludes roles held only through a tenant-wide grant. These
choices preserve the original scope when existing subject policies are converted.

Clearance for a marking can be granted to people, groups and roles. Who may
grant clearance is itself a key holder rule (marking authority), and grants
never exceed the granting person's own authority.

### Verified identities and configuration writes

Verified sign-in claims enter the canonical store only through a short-lived,
signed assertion for the fixed identity-verification audience. The assertion
binds the tenant, issuer, subject, complete verified claims and exact principal;
Postgres checks the signature, expiry and single-use nonce. Request parameters,
ordinary SQL and session settings cannot manufacture verified claims.

Governance metadata reads require the tenant capability and a signed receipt
for the current project and principal. Configuration writes additionally bind
the exact operation and target, current transaction and active human actor.
Changing a rules receipt into a vocabulary, links, jobs or aggregate receipt is
refused. Service accounts can use the precise Library receiver they are
authorized for; they do not receive a general administrative write context.
Cancel and retry receipts cannot rewrite a job's inputs or results. Retry
preserves monotonic attempt numbers so an earlier worker cannot finish a newer
lease.

### Protecting the facts that drive access

Editing a field, relationship or valid identifier that drives a classification
or grant requires current authority for that input. The same statement guards
apply to HTTP mutations, imports, mapping workers and resolution. Owning the
database connection does not make user-supplied source data trusted. Unrelated
fields remain editable without receiving authority over protected inputs.

Creating an entity needs only ordinary write access. A new entity from a
person or source without authority is kept but carries no access evidence, so
grant rules ignore it until a person with authority writes it, an approved
mapping source produces it, or an administrator approves the current inputs
again. Adding a relationship of a type a grant rule follows (for example a
`manages` link) can give someone keys, so it needs authority; relationships of
other types are ordinary content. Writes by a person with authority are
attested as they are written, including mapping runs that person initiated, so
an approval of the existing inputs never has to be repeated for them. A mapping
approval admits every later sync of the mapping while the mapping is exactly as
approved, so scheduled refreshes keep importing.
Changing or removing an existing protected input still requires authority.
Removing or retyping a relationship is protected only when its old or new type
is on one of a rule's paths, or the rule classifies relationship records
themselves. An import that removes stale links of other types, such as intake
submissions in a project whose grants follow only `manages` links, needs no
authority.

A record of a type a classification rule selects is held from every reader
from its creation until the governance pass classifies it. An update holds it
only when it changes something that rule reads (its type, archival, branch, a
field the rule reads or a property the rule restricts), so rewriting other
fields hides nothing. Records of types no rule selects are never held. The
transaction that wrote a record can still read it back and finish its dependent
writes; once it commits, a held record is hidden from everyone, its writer
included, until classification releases it.

Held records are classified on their own lane. Every five seconds the
scheduler's hold loop looks for held records whose check is queued and sends one
held-record drain (`drain_held_records`) on the `access_interactive` queue. That
drain leases only those checks, so a rule application or a refresh of records
that stay visible never delays them. The one-minute governance drain still runs
as the safety net. Each hold records when it was placed (`created_at`), and the
loop exports the number of held records and the age of the oldest
(`lodge_access_held_records`, `lodge_access_oldest_hold_age_seconds`).
`LodgeAccessHoldsStale` pages when a record has been hidden for more than five
minutes, which also catches a record whose check failed for good and is held
until a later refresh. A maintenance quarantine is not counted: it waits for an
owner's review by design.

A rule whose requirement comes from a related record, such as a patient who
needs the key their ward names, also depends on records it does not select.
Changing one of those records (the ward's field, or a link the rule follows)
opens a dependent scan for the rule, naming the records the write changed. The
governance worker takes the scan within a minute: it queues a re-check of every
record within the rule's reach of the changed records and closes the scan in
one transaction. When the reach is too large to queue record by record (more
than 50,000 records), mixes relationship and lineage steps, or the rule selects
relationships or table rows, the worker reapplies the whole rule instead. A
write that cannot name the records it changed reapplies the rule the same way.

Recomputing access never hides the project or blocks a reader. Until a re-check,
a grant refresh or a rule application commits, each record keeps the requirement
it last committed and each person keeps the keys the rules last gave them. Only
a held record (a new one, or one whose own rule inputs changed) is hidden while
it is classified. So a change that narrows access through a related record,
such as removing the link that gave a ward lead a patient, takes effect when the
refresh commits rather than at the write. The worker runs those refreshes ahead
of re-checks that cannot change anything: held records first, then grant
refreshes and records a write reached. A refresh that fails for good closes
access instead of leaving it: the record is held and the person loses the
rule's keys until a later refresh succeeds.

A copy freezes the requirement it reads into a new artifact, so copies are
stricter than reads. Copying operation requirements, attesting a branch copy,
capturing pipeline snapshot evidence, admitting a complete table selection and
recording approval evidence all wait while the source is held, while a write
reached it and its re-check has not committed, or while a rule that selects it
is being applied or scanned. A pipeline step that meets this waits and resumes
on its own instead of failing.

A data write never withdraws grants itself. It queues a grant refresh only for
rules that read what it changed: a relationship write only for rules whose
paths follow its type, an entity write only when it changes the record's type,
archival, branch or a field the rule reads. The refresh replaces each person's
grants with exactly what the rules give now. Role, group, claim, capability and
direct grants read no records and are never refreshed by content writes.
Removing a person, a group membership or an approval still withdraws access
before that change commits.

A mapping approval approves the mapping, at its approved configuration, as a
trusted source. It records the table revision a person reviewed when granting
it, and it admits each later run of the same mapping with that run's own
revision, while the mapping is active, what it writes is unchanged and the rule
is at the approved version. Lodge keeps the complete approval snapshot.
`lodge_mapping_input` compares only what decides the records written: the table,
the branch, the mapping version, its status and its configuration. A column the
mapping does not read, the schema pin that follows it, a paused refresh, a
renamed mapping and its write-back settings do not end an approval or withdraw
anyone's grants. Changing what the mapping writes, changing what the rule reads,
revoking the approval, or the approving person losing authority ends it. Because
later syncs are trusted, anyone who can change the rows of the mapping's table,
by upload, connector sync, pipeline step or table edit, changes what the rule
reads. Approve a mapping only when you trust everyone who writes its table, and
revoke the approval when that changes. The worker restores the persisted
initiator, current source approval, run and lease for each actual write batch,
including side sessions. Approval withdrawal or loss of the approving person's
authority immediately removes derived grants and holds affected classifications
before commit. Classification never drops an unapproved related input to
construct a weaker partial result. Each independent rule retains its own hold
until that rule successfully reclassifies the affected record.

Renaming a rule changes nothing it decides, so its version, approvals and grants
stay. Any other save makes a new version. When the new version reads the same
content as the last version anybody confirmed, and the person saving it may
confirm the rule, its approvals carry to the new version as that person's own,
in the same transaction (`rule_trust.carry_confirmations`). Turning a rule
off and on, changing the keys it gives or the values it compares a field with
all read the same content. When a classification rule that names its record
types reads what it did plus another property of those records, the sheets that
write other record types carry, because none of them can set that property. The
sheets that write the selected types, and the records confirmed as they were,
ask again. A rule that covers every record type except the ones it names carries
everything when an edit only names more of them: it then reads part of what was
confirmed. Reading another identifier, link or record type carries nothing. Carrying reviews nothing: each record
keeps the digest it was confirmed with, so a record changed since, or never
confirmed, is still held, and a mapping is carried only while it is as confirmed.
Withdrawing a mapping's approval withdraws every one that rule version holds for
the mapping, so an older one that had lapsed cannot count again, and withdrawn
approvals are never carried. Each carried one writes an
`access.inputs.approval_carried` audit event naming the approvals it replaces.

Replacing a mapping with a new version carries its approvals to the new mapping
when the person making the change may confirm the rule
(`revision_trust.carry_trust_forward`). Otherwise the sheet waits.

A sheet that needs confirming appears under waiting sheets
(`GET /api/admin/access/projects/{project_id}/waiting-sheets`) as soon as a rule
that trusted it no longer does, before any record is held or refresh refused. A
sheet whose approval somebody withdrew, or that the rule no longer reads, is not
listed. When an automatic refresh
was refused, the refusal names the rule and the sheet shows `updates_paused`.
Confirming it releases the refresh hold, and the next freshness sweep refreshes
the mapping without waiting out the failure backoff.

A mapping on a project branch can be approved the same way, from **Approve a
mapping source** (the picker lists mappings on open branches with their branch
name). The approval is scoped to that branch: it admits only a live, leased run
of that exact mapping on the same branch, reading a revision of Main's table or
of that branch, and only while the branch is active. A run of the mapping on
Main or on another branch is refused, and archiving the branch ends the
approval. Approving it attests the branch records the mapping already wrote, so
their holds are released. A merge relabels the mapping onto Main, which changes
the approved row, so after a merge the mapping needs a new approval on Main
before its runs may write rule inputs there. The approvals list keeps showing the
branch an approval was given on.

Converting a persisted subject or property policy preserves its complete original
source privately, with an opaque audit reference available to rule administrators.
Conversion approvals have no invented human actor. They apply only to the exact
existing records and semantic inputs captured in that conversion transaction;
they cannot approve future records, a reused deleted record ID, or later edits.
A newer human input review replaces the earlier evidence and revoking that review
does not revive an older conversion approval. Original conversion evidence is
immutable, including after its public rule or project is deleted.

Rules that select saved record IDs scan those records and their own previous
physical effects or holds. Changing the selection withdraws the old effects
without rescanning unrelated records or removing a sibling branch's requirement.
ID comparisons retain their exact stored spelling and all configured conditions.

Resolution review has two sources: identifier preflight and staged resolution
results. Identifier preview runs the four existing claim builders in a
disposable transaction. It retains complete private before/after proposals and
their concrete source pins, while rolling back every live claim, namespace,
source, event and outbox mutation. Approved publication applies that exact
proposal through current guarded writers; it does not rerun mutable derivation.
Resolution-result review instead pins the exact staged memberships, prior
active revision and member facts before the existing atomic activation.

Both reviews use persisted jobs with visible progress, cancel and retry.
Publication rechecks the exact rule definitions, run or revision, source facts,
current authority and worker lease. Authority withdrawal serializes with the
existing publication lock; cancellation and review withdrawal remain writable
through an independent control session and can roll back a long publication.
An actorless scheduled run must use reviewed inputs rather than inheriting the
database owner's authority.

A resolution can be active before its entity rewrite finishes: the resolution
worker commits each rewrite batch separately, and a branch merge leaves Main's
rewrite to Main's next resolution run. The run that finishes the rewrite uses
the activating person's current authority, or, when that person no longer
holds it or none was recorded, the authority of the person who started the run.
A signed-in merge records the merging person as the activator. When neither
holds authority over the records the rewrite changes, the run stops before
writing and Run health says "Duplicates can't finish applying resolution #N"
and that someone who manages the project's access rules must run Duplicates.

Access administration includes the signed-in global administrator's own account
in person choices, so an operator can explicitly appoint their own key authority
and manage their own grants. It does not enumerate unrelated global accounts or
create any clearance merely because the person is an administrator.
Appointing, changing or removing key authority requires holding each authority
being delegated or withdrawn. The tenant capability to manage marking authority
alone can appoint only the first operator of a marking that has no authority,
no access tuple and no active seal. It cannot take over a marking in use.

Managed pipeline runs use their saved active initiating person. If that person
is missing or inactive, execution and delivery use the pipeline's current active
owner. A pipeline's owner is the person who created it or last changed its
behaviour: any edit beyond the name and description (steps, triggers, delivery,
writeback, notification or policy settings) by someone other than the owner
makes the editor the owner, so a scheduled run never acts on authority the
previous owner did not approve. Only a tenant administrator can name somebody
else as owner, including keeping the previous owner across such an edit. Owners
must belong to the project's tenant; an active global administrator without a
tenant can own a pipeline only by taking it themselves. If neither person is
available, the run blocks with an instruction to reassign the owner. Outbound notifications and connector writes check every upstream
source before queueing and again before sending. Table delivery requires export
access to every authenticated row and included column; it cannot send a partial
result. Ledger checks and identity filters read only admitted values.

Queued pipeline work also checks that its project branch is still active.
A closed branch fails the run and unfinished steps before execution. The
execution transaction locks the active branch against a concurrent closure;
an earlier queue or preflight check does not authorize later execution.

Saved pipeline outputs and queued effects retain immutable, signed evidence for
exact values, source fields, run, step, tenant and initiating person. Read and
export floors remain separate: internal reads do not require export clearance.
Queueing, delivery and downloads check both retained requirements and current
source admission. Writeback review and mutation responses apply retained/current
read admission to the reviewing person before returning saved payloads.
Removing a source rule or replacing its current value cannot
declassify an older saved value. Outputs created before evidence capture fail
with an instruction to rerun their producing step; their values are preserved.
Actual artifact producers and content writers also retain input read/export
floors as independent canonical contributions, so direct file, document and
workspace access follows the same restrictions. Existing output references are
not reclassified by discovery or completion.
Agent reads checkpoint their actual selected requirements before returning
values, including ontology queries, SQL predicates and checked-out table rows,
model results, document units, and staged file bytes outside declared inputs.
SQL counts retain their input population and predicate fields. Graph SQL uses
current viewer metrics; shared layout coordinates are unavailable in SQL.
Checked-out inputs retain original values and match authenticated row identities
to current requirements; missing or ambiguous identities stop the read. Cached
staged files require their original receipt and matching complete byte digest.
Generated files, document edits and canonical table writes retain these floors
before publication. Progress and event responses also check retained input read
requirements under the current viewer.

Ontology writes check the requested operation before forking or changing a
record. A field's write-only requirement applies to changes to that field;
deleting a relationship requires its complete property permissions. Public
entity pictures check the publication operation independently of write access.

### Property and column restrictions

A complete access requirement can apply to a single property or column instead
of a whole record.

- **Entity and relationship properties.** A protected property's value moves
  out of the record's `properties` column into `entity_restricted_properties`,
  one row per value: `entity_id` or `relationship_id` (exactly one is set),
  `property_name`, `value jsonb` and the value's own `access_tuple_id`, under
  its own policy. A person who is not cleared reads the record without that
  key: the value is absent, never masked or replaced with a placeholder.
  Postgres has no per-viewer column security, so a separate table is the only
  way to enforce this in the database.
- **Per-record field restrictions.** A rule's requirement for one property can
  be derived from each record, like a whole-record requirement, so "only this
  patient's clinicians read `diagnosis`" holds per patient while the front
  desk still opens every patient. Use two scope dimensions: one that
  opens the record (the patient's own key, or `front_desk`) and one that reads
  the protected fields (the patient's own key only).
- **Derived copies of protected values.** Tables that keep one row per property
  (`ontology_property_values`, `ontology_property_provenance`,
  `entity_timeseries_property_refs`) hide only the rows of the fields a reader
  lacks, so the record still appears in search, filters, value menus, graphs
  and workspaces. A map placement is hidden only when it was read from a
  protected field. Tables that mix several fields in one row (profiles,
  embeddings, briefs, identifier claims, state context) hide the whole record
  from a reader who lacks any of its protected fields. Filtering, counting or
  summing a protected field therefore reveals nothing about records whose
  value the reader cannot see.
- **Writing a protected field.** A writer must be able to read every field it
  changes. In a published app, a change to a field the viewer may not edit on
  a record they can open is refused with 403 and code `field_not_editable`,
  naming the refused fields; a record they cannot open still reads as not
  found. Clearing a protected value goes through
  `lodge_clear_protected_values`, which refuses a caller who cannot read it.
- **Data table columns.** Live column requirements and schema markings both
  constrain the table reader. A reader must satisfy every applicable clause;
  colliding case-folded column names are withheld together.
  Canonical column keys use PostgreSQL `lower`, preserving original schema
  spelling as private contribution evidence. Python case conversion is not
  equivalent for quoted Unicode names such as `Straße` and `İ`. Contributions
  that normalize to one key retain every requirement.
- **Data table rows.** A classification rule can target one exact table and
  derive requirements from its raw columns and selection conditions. Each
  independent rule retains its own row contribution. Existing-row review and
  reclassification run as cancellable worker jobs over the actual data, with
  the source transaction, rule version and publication lease pinned. A preview
  reports exact row counts rather than approximating with table metadata.

Existing column keys require a source-backed owner review before legacy access
gates can retire. `review_table_column_keys` retains complete schemas, saved
payloads, rule definitions and tuples. It repairs only a uniquely proven original
column from the applied source. Ambiguous or missing evidence quarantines the
whole table for reads and other governed operations, including saved schema
payloads, without deleting or guessing the original contribution. The source
must be reviewed or rerun before a successful review can release its quarantine;
independent rule holds remain in place. Rule workers release only rule-owned
holds and cannot clear maintenance quarantine, even when their source IDs match.
The read-only
`assert_table_column_keys_ready` fence rejects unresolved or changed evidence.

For example, a hospital network can split patient-visible from internal-only
fields with a property marking (`internal_only`) on the patient type, which patients and
relatives are not cleared for. Fields only a patient's own clinicians may read use a
per-record field restriction as described above.

## Enforcement

### Postgres tables

Every table that holds data a viewer can read gets `access_tuple_id` and a read
policy. The tenant isolation policy stays as it is, and the access policy is
added next to it.

| Group | Tables |
|---|---|
| Asset records | every table in the asset registry: `data_tables`, `documents`, `files`, `videos`, `connector_configs`, `model_assets`, `web_corpora`, all workspace tables, `transforms`, `managed_pipeline_definitions`, `published_datasets`, `tabular_ontology_mappings`, network projections and mappings |
| Ontology content | `entities`, `entity_relationships`, `tabular_relationship_bundles`, `entity_restricted_properties`, `entity_identifier_claims`, `ontology_property_values`, `ontology_property_provenance`, `entity_timeseries_observations`, `entity_timeseries_cache`, `entity_search_terms`, `entity_profiles`, `entity_geo_positions`, `entity_brief_snapshots`, network projection nodes and edges, facet summaries |
| Document content | `document_chunks`, `document_elements` |
| Vectors | `entity_embeddings` and the pgvector collections (see below) |
| Lineage | `asset_edges`. An edge is visible only when both ends are |
| Folders | `asset_folders` |

**Bundled relationships.** Aggregate tabular mappings store relationships as
slots of `tabular_relationship_bundles` rows rather than `entity_relationships`
rows. Each slot carries the requirement a physical edge would: its own
relationship requirement combined with both endpoints'
(`access_tuple_ids`, one per slot). The row's `access_tuple_id` is the source
endpoint's requirement, enforced by the row policy with the source's holds.
Readers test each slot with
`bundled_observation_visible_sql` (the bundle views apply the same test), so a
slot hidden by its target or its own requirement disappears exactly as a
physical edge would. The database stamps slots on every write; endpoint and
relationship requirement changes restamp affected bundles once per
transaction, at commit, and refresh projection edges derived from them. A bundle
naming an endpoint that does not exist yet stays unreadable in governed
projects until the endpoint arrives. Rules classify, traverse and depend on
bundled relationships through the same source as graph readers, bundle changes
re-evaluate rules like physical edge changes, and bundle writes that change
rule inputs need the same authority.

Graph totals, packed artifacts, operation graph inputs and approved benchmark
sources use the logical relationship identity. Multiple observations of one
relationship count as one edge. Saved operation inputs retain every included
relationship's requirement; later restrictions tighten that saved history even
if the live relationship is subsequently reopened. An unresolved historical
source remains unavailable until its exact historical requirements can be
verified. Caller-specific metrics are computed over admitted topology; counts
reuse that partition and skip unrequested centrality calculations.

Rows derived from a record (claims, chunks, cache rows, search terms) copy the
record's tuple id when they are written, so their policy needs no join.

**Who the transaction runs as.** `access_settings.py` already stamps
`lodge.principal_kind` and `lodge.principal_id` on every transaction. Two
changes make this safe to enforce:

- **A transaction with no principal sees no governed rows.** Today an empty
  setting means "see everything". That becomes an explicit system scope.
- **System work runs on its own connection pool** as a role the policies do not
  apply to. Materialization, resolution, connectors and maintenance read
  everything by design. Under any policy, Postgres refuses to use trigram, JSON
  and array indexes for a query's own conditions, which is why `entities` and
  31 other tables police writes only today. Running system work outside the
  policies keeps those plans fast. The pool is available only in worker
  processes. A contract test fails if request-handling code can reach it. The
  role is a dedicated `BYPASSRLS` role where the Azure server admin can create
  one, and otherwise the table owner, which Postgres already exempts and which
  migrations already use.
- **Work done for a person runs as that person:** requests, agent runs,
  app reads, scheduled exports a person owns. The job carries the principal and
  the worker stamps it.

Administrative user and tenant compliance exports use a signed, transaction-bound database receiver with a frozen table and column allowlist. It checks the active person’s current tenant governance or system administrator authority, confines every section to the requested user and tenant, and reconstructs protected properties without applying per-record rules. Compliance exports and database-backup downloads require a durable audit event before returning content.

**Search under the policy.** Viewer requests still need trigram name search,
JSON filters and vector search on policed tables. Each such lookup runs in a
`SECURITY DEFINER` function that returns candidate ids only. The caller then
reads those ids from the policed table, so only visible rows come back. The
candidate function also checks the original caller's visibility before returning
identifiers. A contract test checks that search definer functions return ids and
nothing else.

**pgvector collections.** `document_embeddings`,
`document_workspace_embeddings` and `entity_profile_vectors` have no tenant
column and are reached over asyncpg, which `access_settings.py` does not stamp.
They gain `tenant_id` and `access_tuple_id`, and the asyncpg pool stamps the
same settings.

**Agent SQL.** Every row the agent SQL tools return reaches a model, so the
catalog, table reads and ontology views apply the `agent` operation as well as
read rules. A table withheld from the agent is neither listed nor queryable,
and the ontology and graph views drop withheld records and strip withheld
fields. A table saved from agent SQL inherits, as whole-table requirements,
every table, selected-column and read-row requirement of its inputs for every
operation. Graph metrics are withheld, with a note in the result, whenever any
projected node or edge is withheld from the agent. Operation runs are filtered
only for whole-run agent denials, because field names inside a run's
parameters, result and error have no defined requirement naming. A person's
historical table checkout outside a pipeline step is admitted for the agent on
the current table and its selected columns, and per-row agent requirements are
not enforced there because older snapshots carry no row evidence.

Interactive `query_project_sql` calls run in a supervised process with a
30-second deadline, a 15-second database statement timeout and a 10-second
idle-transaction timeout. They share the workbook-reader concurrency limits:
two per project, four per tenant and four across the installation. Invalid
page sizes or offsets are refused before the query starts; inline pages accept
up to 5,000 rows. Each API replica admits one reader. Linux reader processes
have a 2 GiB address-space limit, use two malloc arenas and Arrow's system
allocator, and refuse to start if either limit cannot be applied. Python SQL
staging uses its own execution path.

### Data stored outside Postgres

Data table rows are Parquet or Iceberg files in object storage. File, document
and video originals are blobs. Postgres cannot police them, so:

- **One reader.** Viewer reads of table rows go through one function that takes
  the principal's visible tuple set and column clearances, filters rows on the
  table's `__lodge_access_tuple` column, and drops restricted columns. System
  work (materialization, connectors, transforms) reads through the same module
  with the system scope.
- **One blob gate.** Viewer downloads of originals go through capability URLs
  that are issued only after the asset's tuple is checked, and media tokens
  re-check on redeem. Inline previews use read access; saving an original,
  downloading a derivative, or sending content outside Lodge requires export
  access. Media and file links retain that operation when redeemed. Bytes
  derived from an uploaded file, such as site-model tiles and entity meshes,
  also require reading that file. Binding a file as an entity's geometry
  publishes it to every reader of the entity and requires export of the file.
  Changing a site model requires write on the entities it models.
- **Nothing else may open them.** A contract test lists every module allowed to
  open table data or blobs. The list may only shrink.

The canonical table copy writer streams the selected rows and columns after
checking current read and export access. It authenticates the complete stored
row before selecting cells, carries every operation's restrictions into the
destination, and creates fresh destination-bound row signatures. Native and
Iceberg sources can be copied into either format. Empty results retain their
physical column types and one empty snapshot; large cell values remain complete.

A copy publishes its schema, files, statistics and single head in the caller's
transaction. A first branch edit likewise creates its independent physical
snapshot and carries the source's current rule certificates atomically. Neither
path commits part of the copy while the rest is being prepared.
The branch publisher admits the exact source, destination, files and head before
writing them, then proves complete stored-row equality before commit. Missing
proof rolls back the fork. Its completed receipt cannot authorize later edits;
those require the caller's ordinary write permission. The physical source read
refuses any hidden row rather than dropping it from the copied population.

Schema marking IDs are resolved in the exact source table's project. Unknown or
foreign IDs hide only the affected column. A saved transaction keeps its own
schema markings alongside current table rules, including direct Arrow, streamed,
SQL, preview and export reads. Catalog and history pages resolve complete batches;
they do not add legacy aliases to a person's clearances. Copies preserve canonical
requirements while keeping original schema UUIDs unchanged.

Source observation reads can select complete mapping identity groups. They use
the materializer's identity and filter semantics, inspect every matching stored
row, and refuse a group if any contributing row is unavailable for the requested
operation. A missing group or an unfinished iterator cannot certify complete
evidence. Unrelated hidden groups remain excluded. Physical authentication keeps
the original complete row internally while public batches contain only admitted
columns; ordinary visible reads retain their file and row pruning.

Fresh outputs are recorded in the existing storage ownership ledger before
external writes. A successful SQL commit adopts those exact objects. Rollback
attempts every owned compensation, and the governance cleanup worker recovers
allocations left by a crashed process. Recovery waits for the exact owning SQL
transaction to end, preserves surviving live or historical references, and
retains a competing Iceberg catalog publication. Allocation recovery uses the
same durable cleanup progress and cancellation surface as other table cleanup.

### Aggregates and shared benchmarks

Aggregation has two explicit modes, available consistently through apps,
tables, charts, exports, agents and APIs:

- **Visible records.** Apply the viewer's row and property/column restrictions
  before calculating averages, counts, totals or other metrics. A patient's
  average uses their visible records; a ward lead's ward average uses the records
  that lead may read. Hidden values cannot contribute through a filter,
  grouping, denominator, ordering or join. Empty results remain empty, rather
  than falling back to a broader population.
- **Approved benchmark.** A versioned aggregate release rule authorizes a
  defined calculation over restricted inputs for a defined audience. An
  patient can compare their results with an approved clinic benchmark, or a
  department can compare its results with an approved company average, without
  gaining access to other people's or departments' records. There is no
  implicit aggregate bypass and no generic right to query hidden records.

**Release rules are configuration.** Each rule identifies its tenant and
project, source assets and properties, metric and contribution unit, cohort,
allowed grouping and filters, result audience, refresh schedule, privacy
controls, and approving authority. A cohort may be fixed or determined by a
bounded rule such as the viewer's assigned ward. Client-supplied filters or SQL
cannot widen that definition. Approval must cover every source restriction
being relaxed and every marking involved; an app author cannot approve a
release merely because they can build the app. No release crosses a tenant or
project boundary without a separately authorized sharing policy.

**Execution and storage.** A trusted worker computes the approved metric from
the specified inputs. Requests cannot access its system pool or substitute a
different query. Only approved aggregate results are persisted with their own
audience tuple and read through ordinary row-level security. Postgres policies
protect the result rows; the trusted calculation and release checks decide
whether those rows may be created. External table inputs use the same system
reader as other governed jobs. Ad hoc calculations over visible records run as
the viewer. Long-running releases expose durable status, progress and cancel.

**Privacy controls protect the whole release.** Each rule must state the
protected unit, such as a distinct patient or employee, rather than treating
many observations from one person as a large group. Suppress small cohorts,
limit individual contributions, and check whether one contributor dominates a
result. Counts, denominators, totals and related cells are governed outputs
too: suppress complementary cells when a total would reveal a hidden cell.
An average is not automatically safe because a minimum count passed.

Related queries and successive releases share a disclosure policy. Restrict
overlapping filters, drill-downs and refreshes that could reconstruct a hidden
value by subtraction, including changes in cohort membership over time. Use
fixed cohorts, release history and contribution limits where sufficient;
flexible statistical queries require a specified privacy mechanism and
budget. Rounding and rate limits alone do not establish safety. If a rule's
controls cannot establish an allowed release, fail closed without returning
the partial value or exact suppressed population. The audience sees a compact
"Not enough data to share" state when applicable, without contributor names
or hidden counts.

**Lineage and audit remain intact.** A released benchmark retains private
lineage to its sources, the rule and approval version, source snapshot, exact
calculation, privacy decisions and release time. Its broader audience applies
only to the approved result, never to raw records, identifiers, intermediate
results, citations or drill-through links. Anyone combining the result with
other data still follows ordinary lineage restrictions. Additional aggregate
releases require their own applicable approval and disclosure checks.

**Revocation and reuse.** Every read rechecks the rule's active version and the
viewer's result audience. Revoking a rule, changing an approval or restricting a
source invalidates affected releases until they are reviewed or recomputed;
cached and materialized copies cannot retain access. Cache keys distinguish
tenant, project, source snapshot, rule version and authorized audience. Visible
record calculations also distinguish the viewer's effective access version.
Server-held exports and publications carry the result's restrictions and use
the same release checks. A downloaded file cannot be recalled; download
permission must be explicit, and the file identifies its approved audience,
rule version and snapshot time. A UI label identifies the population and period,
so "Your average" and "Clinic benchmark" cannot be confused. Exact source details
remain available only to authorized auditors.

### Branches

Branch copies can have different physical ids, including copies of graph
records that later merge into Main by membership. Folder placement and direct
assignments follow the logical asset, independently of those physical ids.

For copied assets, private logical-access records hold the direct requirement
and map each physical identity to it. The branch change ledger links
a new copy before its transaction commits. Changes to the direct requirement
update every instance and its dependent content in the same transaction;
ordinary reads still use each record's indexed effective tuple. Deleting one
physical instance retains its identity mapping and the logical policy for its
surviving copies. Restoring any recorded identity does not remove that policy. Assets without copies
continue using their existing tuple fields without allocating copy metadata.

### Saved history

Saved asset versions, workspace navigation states, table schema snapshots,
collaborative state, and exact operation graph inputs carry their source's
requirements. Whole payloads also require their constituent records: restricted
properties, document chunks and elements, pinned entities, and graph inputs.
Saving history locks the exact source rows for update before collecting their
contents, and graph inputs lock each entity and relationship as they are read.
Writers of those records, or of their properties, chunks and other contents,
already hold the source row, so a capture waits for writes in flight and later
writes wait for the capture. A concurrent classification change or child
deletion therefore cannot strip a captured requirement. Writers take a history
lock only for a source that has saved history, so bulk loads take none.
Changing a live classification updates saved history in the same transaction.
Removing a grant immediately hides both current records and protected history;
making the live asset open does not publish its older restricted contents.

Restoring an asset version adds the saved payload's requirements to the target
before copying its contents. Branch merges carry hidden versions, schema history,
and operation inputs forward without reading their payloads into the merge service
or clearing their restrictions.
The database assigns version numbers across all history, including versions the
writer cannot read. Saved version, navigation, schema, and operation-input
payloads are immutable; collaboration state remains mutable for live editing.

History reads use stored access tuples and a source-resolution flag. They do not
traverse lineage or parse payloads per read. Private graph-input references retain
the requirements of each included entity and relationship, including property
restrictions. They preserve the original input identity while tracking a renamed
source or its surviving branch family; the exact graph text and digest stay
unchanged.

Migration `0689` installs history-table protection and registers every source
with saved history before any source trigger exists. It then installs each
source trigger in its own short, retried transaction, registers existing graph
inputs, and backfills history in resumable batches of 500 metadata rows. Rows
not yet backfilled read as they did before the migration only while no access
tuple exists; once anything is classified they stay hidden until backfilled.
Unresolved legacy sources remain stored and hidden. Reusing
an unknown identity cannot make that history readable; a known personal source
can recover history only within its original scope. Project history follows a
tenant move only when the project itself has moved; changing an asset alone
cannot transfer its older history. Downgrade refuses to remove
enforcement while access tuples exist.

## Lineage

Every edge in `asset_edges` carries restrictions downstream:

- **Markings** always flow to the downstream asset or record. Only an explicit
  declassification by someone with authority over that marking removes one, and
  it is audited.
- **Row scope** flows when rows map to rows. A transform output keeps the
  `__lodge_access_tuple` column of its input rows. When the transform combines
  rows (aggregates, joins), each output row requires access to every input's
  tuple. Same-dimension requirements from different inputs stay separate;
  unioning them into alternatives would widen access. An aggregate may receive
  a broader audience only through the approved benchmark release process above.
- **Entities materialized from a table** get the tuple of the source rows they
  came from, in addition to their own classification.

Today the propagation code only follows edges between two entity or
relationship records, and production creates none, so in practice nothing
flows. The new propagation follows edges between all asset kinds, runs when an
edge is recorded and when an asset's tuple changes, and reconciles in the
background with a cursor so it reaches every row.

## Folders

A project holds a folder tree. Every Library asset is in exactly one folder, and
the project root is a folder. Folders are on Main only, like other governance
settings, and a branch copy of an asset stays in its logical asset's folder.

```
asset_folders(id, tenant_id, project_id, parent_id, name, scope_requirements, markings,
              own_access_tuple_id, access_tuple_id, has_open_content, trash fields)
asset_folder_placements(project_id, asset_kind, logical_asset_id, folder_id,
                        access_tuple_id, trash fields)
asset_folder_content_tuples(folder_id, tuple_id)
asset_shortcuts(id, folder_id, target_kind, target_id, access_tuple_id, ...)
```

- A folder's **markings** apply to everything below it. A subfolder can add
  markings and cannot remove inherited ones.
- A folder's **scope** applies to everything below it unless a nearer folder
  sets its own scope for the same dimension. The nearest folder naming a
  dimension decides that dimension, so a department folder inside a site folder
  is limited to both the site and the department.
- Each folder's effective requirement is interned as a tuple and written to the
  contribution store as a `folder` contribution for every asset placed directly
  in it (`source_id` is the containing folder). Changing a folder's settings or
  moving a folder recomputes the folders below it, and moving an asset replaces
  its single folder contribution. Everything derived from the asset follows
  through lineage propagation.
- A folder is visible to a person who holds its scope or can see at least one
  thing below it. `asset_folder_content_tuples` summarizes the tuples of the
  visible things below each folder; it is widened as items are added and rebuilt
  before commit when items leave or change.
- Folders hold whole assets. Rows inside one table are divided by classification
  rules, not folders. Ontology records (entities and relationships) and kinds
  that have no Library entry (connectors, web corpora, tabular mappings, graph
  projections, conversations, operation runs) are governed by rules and are not
  placed.
- A new asset is placed when its transaction commits, in the folder named by the
  `X-Lodge-Library-Folder` request header when the caller can see that folder.
  An explicit unavailable destination refuses creation, so the asset cannot
  lose its intended folder restrictions. Without a destination, a person's own
  work lands in their My files (see My files) and automation lands in the
  project root.
- Trash is archiving seen from the Library. Archiving an asset by any path puts it
  in the trash and restoring it takes it out. Trash keeps items for 30 days and
  restores them to their original folder, or to the root when that folder is
  itself in the trash. An item or folder that lands at the root keeps the
  requirement its trashed folder gave it (an asset as a requirement retained on
  the asset, a folder as a retained folder requirement its descendants
  inherit), so restoring by any path never declassifies anything.
- Deleting forever retires the placement but keeps the asset row. When a
  connector resync or re-ingest brings that row back, the asset is placed again
  as a new asset would be (the named folder, else the person's My files, else
  the project root) and keeps the requirement its old folder gave it.
- Trashing, moving, restoring or deleting a folder or trash batch reaches
  everything below it. The caller must be able to see every folder and read and
  change every item it reaches, or the request is refused as not found.
  Emptying the trash skips batches holding anything the caller cannot change;
  the retention sweep removes them later.
- A shortcut points at an asset or a folder. It carries the target's tuple, so
  nobody sees a shortcut whose target is hidden from them, and it grants nothing
  the target does not.
- Folder and placement rows are written only by `lodge_library_*` database
  functions. They validate tenant and structure, and the routes check that the
  caller can see and change every named item before calling them. A preview of a
  move or a folder setting runs the real function in a sub-transaction that is
  rolled back.

## My files

Each person has a My files folder in every project they work in, like My
Drive. It sits under the Library root with `kind = 'personal'` and the
person's id in `owner_user_id`, which every folder created inside it inherits.

- **Owner only.** A restrictive row policy on `asset_folders` shows a personal
  tree to its owner alone. Project administrators, tenant administrators and
  system administrators have no exemption. Placements, shortcuts and Library
  listings read through the same policy, so another person never sees the
  folder, its subfolders or its name.
- **Your test versions.** The My files page also lists the apps the person has
  changed on branches they created and that are still open, each linking to that
  version running (`GET /api/projects/{project_id}/library/my-app-versions`).
  These are links to branch copies, not items in the folder: they need
  `app.read` and `branch.read`, leave the list when the branch merges or closes,
  and are not hidden from other people who can open the branch.
- **Private items, not a restricted folder.** An item placed in My files gets a
  canonical sharing restriction whose recipient list is just the owner (the
  rows a restricted share naming only the owner would write, plus the owner's
  grant in the same transaction). A folder requirement could not be widened by
  sharing one item. A sharing list can. Sharing an item from My files reaches
  exactly its recipients and nothing else in the folder.
- **No hand-written access to sharing keys.** A grant rule naming a sharing
  dimension must be managed by that dimension's own sharing source, and may
  not grant the whole dimension. A database trigger on `access_rules` refuses
  anything else, so an administrator cannot write a rule that grants them
  another person's private item.
- **No effect on other people's agent tools.** The in-app agent offers its full
  tool set only to a person whom row security alone restricts correctly. Another
  person's private item qualifies: it is hidden whole, and
  `lodge_project_hides_only_private_items` is true when such items are all a
  person misses. A record, field or operation rule, or an item shared to view
  only, still limits that person's agent to the governed reading tools, and
  tool search then says a data access rule is the cause.
- **Owners share their own items.** The owner of an item in My files may change
  its sharing list without the project's sharing capability, as in Drive,
  including which recipients are viewers and which are editors. The durable
  sharing job accepts the owner as its initiator on the same basis. Moving or
  trashing an item checks its editor list as well as the folder's.
- **Busy during a data load.** Trash, restore, delete forever, renames and
  undo share the project lock a running data load holds. A person's change
  waits up to 15 seconds for it, then is refused with a 409 saying nothing
  changed and to try again in a minute. Background copies wait for the lock
  instead.
- **Hidden from View-as.** An administrator viewing the project as its owner
  sees neither My files nor the items shared with that person. A view-as
  session reads under its own id, which owns no folder and is on no sharing
  list (see [View as](#view-as)).

**Where new items go**

| Created | Destination |
|---|---|
| Inside a Library folder (the request names it) | That folder |
| From a create dialog in the app | The folder the dialog's Location shows: the folder being browsed, else the project root, unless the person changes it |
| By a person outside a folder through the API: chat, any workspace page | That person's My files |
| By an agent acting for a person | That person's My files |
| By automation: pipelines, their agent steps, connectors, schedules | The step's output folder, else the pipeline's output folder, else the pipeline's folder, else the project root. Never My files |
| Brought back after delete forever (a connector resync, a re-ingest) | Placed again as a new asset by the rules above. It keeps the requirement its old folder gave it, so coming back never declassifies |
| A connection's pipeline (the one holding its sync step) | The project root. Never My files: anyone who can use a connection can use its pipeline. Migration 0767 moved existing ones out of My files |
| A transform created from a pipeline step | The pipeline's folder, unless the request names one |

Library name and source-picker creates close their dialog when submitted. A
bottom-right activity tray keeps each pending create visible while the person
continues working, including folder creates. The tray can be minimized; finished
items show their result and any error. A saved workspace opens automatically
only if the person has not interacted elsewhere, changed pages, or changed
request identity since submitting. Otherwise **Open** opens the saved item.
An opening failure never retries the create request. The activity belongs to
the signed-in workspace and is cleared when that workspace unmounts.

Requests from people (sessions and the person's own API keys) set the
`lodge.library_destination` setting to `personal`. Agent tool calls run under
the same default. Pipeline runs and their agent steps run inside
`pipeline_destination`, which names the pipeline's output folder and marks the
work as shared, so a pipeline that itself lives in someone's My files writes to
the root. A pipeline's `output_folder_id` names a shared folder for its
outputs. Unset, outputs land beside the pipeline. The API refuses a folder in
My files, in the trash or outside the project. A chosen folder that is later
trashed or made private sends outputs back beside the pipeline, and
`GET /admin/pipelines/definitions/{id}/output-destination` reports that state
so the pipeline settings show it, with a `steps` entry per step that creates
outputs. A step's own `output_folder_id` in its node config overrides the
pipeline's for that step, under the same refusals, and falls back to the
pipeline's destination when its folder is later trashed or made private. Agent
steps and connector syncs started by a step use that step's folder. A branch working copy carries its own
`output_folder_id` and merges it with the rest of the definition. A request
that names a folder the database refuses at commit answers 404
`Destination folder not found`. Uploads finished by a worker carry the destination their request chose:
the request checks a named folder under the caller's own policies, and the
worker places the asset there or in the person's My files.

A person with `asset.upload` can use **Upload files** in a Library folder they
can upload to, including My files, without `asset.write.content`. The upload
uses resumable, safety-checked Blob staging. This does not grant the broader
New menu or permission to edit existing shared assets. Creating subfolders and
other workspace types still requires their respective write permissions.

**Agent folder organization.** Keep files, tables, transforms, pipelines and apps
in meaningful folders rather than leaving a growing list at the Library root.
Reuse the project's existing structure; group by source or workflow and avoid
empty folder trees. The ontology's types, entities and relationships remain the
project model; folders do not create parallel private ontologies.

Use `get_folder(project_id, folder_id="root")`, `list_folder_children` (follow
`has_more` with `offset`), and `list_tree_level` to inspect the Library. Use
`get_my_files` for the caller's private root. Folder, starred, recent and
search listings carry each asset's tags on `asset.tags` and its note on
`note`. `create_folder` and
`create_folder_paths` create folders under a chosen `parent_id`; omitting it
means the shared Library root. `rename_folder` changes a folder's label.
These tools require `read:library` or `write:library` as applicable, in addition
to the caller's normal project and asset permissions. Existing connections must
be approved for these scopes before their tools appear.

When creating an asset, pass its folder UUID as `x_lodge_library_folder` in MCP,
`xLodgeLibraryFolder` in the generated TypeScript client, or
`x_lodge_library_folder` in the generated Python client. This sends
`X-Lodge-Library-Folder`; an inaccessible destination fails closed. Omitting the
header keeps the normal My files default. Choose a shared folder explicitly
for shared project deliverables; do not silently publish private work.

To organize existing items, call `preview_move` with `items: [{type, id}]` and
`destination_id`, then `move_items` with the same request. A plain organization move
with no audience change can proceed. If the preview changes access or crosses
My files, explain that change and obtain the person's approval before supplying
the returned `confirmation_token`; `keep_sharing: true` preserves an existing
sharing list when moving out of My files. Moves preserve asset IDs and pipeline
bindings. Folder organization is Main-only.

Put a pipeline in its intended shared output folder before running it. New
assets from its steps and connector workers land beside that saved pipeline;
existing outputs retain their own placements. Moving a pipeline does not move
its previous outputs. A pipeline in My files writes automated outputs to the
shared root. Folder placement is an output destination, not a dynamic input
selector: pipeline inputs still name their saved connectors, tables and other
assets. Google Drive source-folder selection is a separate connector setting.

**Moving across the edge of My files**

- Only the owner can move items into or out of their My files. Postgres
  refuses anyone else, administrators included.
- Moving an item out into a shared folder opens it to that folder's audience:
  its sharing restriction is withdrawn and the destination folder's requirement
  applies. The move confirmation says so and offers to keep the current sharing
  list instead (`keep_sharing`), in which case only the people on the list keep
  access wherever the item lands.
- Opening an item opens what was made from it. A pipeline output's snapshot
  receipt, a copy or a derived record keeps the requirement its source had when
  it was made, which for a private item is the item's own sharing key. Moving
  the item out of My files, or saving "Anyone in the project" in its Share
  dialog, gives that key to everyone with `project.read` through one managed
  rule (`sharing:<source>:project`, "Open to everyone in the project"), but
  only while no folder above the item carries a requirement. An item that lands
  in Former members gives it only to holders of `project.member.manage`, the
  people that folder admits. An item in any other restricted folder gets no
  rule, so what was made from it stays closed: an output never reaches further
  than its source. The rule is never listed as a recipient and cannot be edited
  as a rule. Restricting the item again, moving it back into My files, moving
  it into a restricted folder, or restricting a folder above it removes the
  rule at once, so those outputs close with the item. The Share dialog's
  sharing job applies a new rule; a move or folder change queues one full
  principal refresh per project, so moving a folder of items writes each
  person's grants once. Migration 0858 gave the same rule to items opened
  earlier whose key a requirement still in use names, under the same folder
  condition.
- Moving an item in makes it private to the owner unless it already has its own
  sharing list. Only items the person created can move into their My files, so
  nobody can hide a teammate's work from the project. Undoing a move applies the
  same rules in reverse, with the same confirmation.

**Shared with me** lists every item whose sharing list names the person, one
of their groups or one of their project roles, wherever it lives, excluding
their own items. The database returns references only. Each item is read back
through its governed table, so anything the person cannot open is dropped.

**Branches.** Branches decide what an item says. Folders, My files and sharing
decide where it lives and who sees it, and that governance is Main-only. A new
asset created on a branch is a row in the same table carrying
`project_branch_id`, so it is placed (and made private) when its creating
transaction commits, keyed by its own id. Merging promotes the same row to
Main, so the placement and its sharing restriction carry over unchanged: a
branch-created item stays in its creator's My files after merge.

**Offboarding.** Deactivating a person, deleting them, or removing their last
route into a project (direct membership, group membership, or the group's
project membership) queues a `library_offboard` governance job from database
triggers, so every path is covered. The worker first checks that the person
really lost access, then turns their My files into `Former members / <name>`.
`Former members` carries a scope requirement held only by people with the
project's member-management capability (its administrators). Each item's
private sharing is withdrawn, so that requirement governs. People the departed
member had shared items with lose access with them. Administrators can move
items out of Former members to give them a new home. The administrators' grant
is applied by an ordinary, observable and cancellable rule job.

## Apps

- **Opening an app** is decided by the app's own tuple, the same as any asset,
  so an app placed in the Executive folder is visible only to executives.
- **Data inside an app** is read as the viewer. A published app no longer reads
  as one anonymous principal. Signed-in viewers read as themselves. An app
  published for its organization is read by members signed in to Lodge, on
  the organization's custom domain or the Lodge host, through a short-lived
  credential bound to that app, member and host; a member without a key
  does not see the records it guards.
- **Benchmarks inside an app** reference approved aggregate release rules.
  Ordinary metrics use visible records. Shared benchmarks use only released
  results authorized for that viewer; neither tiles nor hidden app controls
  grant access to restricted inputs.
- **Outside people** (patients, relatives, customers) are **guest** principals in
  the tenant. They sign in with the app's identity provider or a Lodge sign-in
  link, are linked to the record that represents them, and get keys through
  grant rules like anyone else. Guests hold no project role beyond reading
  through apps they are given.
- **Tiles and sections** inside an app declare an audience as keys. A tile the
  viewer does not hold is not rendered, and its data would be filtered anyway.
- An app opened by a link without signing in reads only open records.
- **Publications** carry a frozen snapshot to readers outside the source's
  rules, so publishing requires export of the source. A mapping-backed network
  reads its node and edge tables through the export selection: a readable
  column with an export restriction refuses the publication, rows the publisher
  may not export are left out, and the read and embed requirements of the
  copied rows are recorded with the snapshot.
- **Embed tokens** release a publication to anyone holding the token. Issuing
  one requires `embed` on the publication for the issuer and, evaluated as the
  token's anonymous guest, on the publication and its source. A snapshot token
  also requires every frozen record to be releasable: each entity and
  relationship must be readable by the guest with no `embed` refusal, and a
  mapping snapshot's recorded row requirements must all be met. The check is
  repeated on every redeem, before a view is consumed, and a refused snapshot
  is withheld whole. A mapping snapshot's row requirements are the ones
  recorded at publish time: a rule added to the live table rows later does not
  reach an existing snapshot, so republish to apply it. Snapshot graphs carry
  per-payload ids, never record ids. An interactive token never ships the
  frozen snapshot. Its live graph applies the rules to each read.

## What this replaces

Each is removed in the same change that ships its replacement.

| Today | Replaced by |
|---|---|
| Subject scopes (`subject_*` tables, `principal_subject_bindings`) | Classification rules, grant rules, access tuples |
| Marking assignments per record (`access_marking_assignments`) | Markings as keys in tuples, assigned by rule, folder, lineage or steward |
| `__lodge_policy__` blocks inside entity properties | Markings |
| Workspace audiences (`asset_audience_*`) | Scope keys on the asset or its folder |
| Per-route subject and marking checks | Database policies and the single readers |
| Public app principal | Viewer and guest principals |

The marking vocabulary, authorities and eligibilities carry over as marking
dimensions, authority rules and clearance grants. Role capabilities are
unchanged.

The conversion retains the complete original vocabulary, authority flags,
clearance decisions, assignments, actors and lineage evidence in private
storage. A missing original actor stays missing. Plain and sealed assignment
variants have separate project keys. Column labels keep their original UUIDs
and schema spelling; admitted table readers resolve those UUIDs through an
exact project mapping. Unknown labels remain restricted.

An inert saved decision adds no content restriction. If it was sealed, its
removal still requires two independently authenticated people and the existing
durable removal job. The operator shows this as a removal approval. Changing
the saved assignment or its evidence invalidates earlier approvals.

Marking source changes commit with every affected record held, then a durable
worker withdraws and applies dependent restrictions in batches of 250. Both
lineage edges and transferred sources use persisted cursors. The marking's Jobs
view shows progress and supports cancel and retry for a person with current
assignment or removal authority over that exact key. Cancellation retains the
holds. Superseded generations cannot publish or retry; only the current source
can release its holds after publication.

Machine-derived restrictions remain owned by their exact original source and
persisted lineage edges. They do not become permanent human decisions merely
because the original key was sealed. Removing a source withdraws only its
derived contributions; independent human decisions and seals remain. Lineage
edits that withdraw these sources require a verified initiating person and
current removal authority for every affected project key. Unproven historical
machine sources retain separate maintenance holds until their exact evidence
is verified or their removal is authorized. Ordinary rule replay cannot clear
those holds. Manual source withdrawal and final sealed publication check the
same destination authority. Each operation is checked separately, so a surviving
AI-use seal cannot authorize withdrawal of an export restriction. Inert lineage
metadata retains its source and removal authority without gaining a content
restriction.

A record merge retains each original decision on the surviving record through
an exact private source link. Origin and the original person are preserved,
including a missing person. The original record remains protected if it still
exists on Main or another branch. Later derived records follow the surviving
source, and withdrawing a source leaves independent decisions intact.

Each sealed operation is independent. Approving its removal releases only that
operation; remaining seals continue to protect derived records. A copied
decision retains its initial seals, while later source refreshes cannot recreate
an approved floor. Its original operation list remains audit evidence. Adding a
manual decision to the surviving record creates a separate source, so later
withdrawal of the original source cannot remove that new decision. A copied
inert decision likewise keeps its separate removal control and exact evidence;
removing its original does not consume that copy's two approvals.

Migrations `0705` and `0706` retired subject-scope policies and
`__lodge_policy__` blocks. They no longer convert them: the upgrade stops, with
the affected projects listed, if an active policy or a block is still stored.
Upgrade such a database to `0706` with Lodge source from before 4 November 2026
first. Inactive policies and their other rows are kept as private evidence, and
a check constraint refuses any write that stores a block again.

Entity-to-entity lineage edges carry the source's scope requirements as an
independent requirement on the derived record. Migration `0705` backfills
existing edges. Source changes and edge removal recompute the affected chain;
cycles do not preserve requirements after their independent source is withdrawn.
Steward markings continue through their own source and approval path.

Both conversions keep every original row in
`lodge_private.legacy_access_sources` and record each created rule in
`lodge_private.legacy_access_rules`. Both stores are immutable. Branch copies
of one logical record share one combined requirement, so copies whose legacy
identities differed now require all of them.

Before removing legacy storage, `assert_legacy_marking_sources_ready` rejects
unresolved sources or changes to captured original decisions and column labels.
It performs no repair and grants no access.

## Asset sharing

The Sharing control on an asset stores named people, groups, roles, guests or
service accounts as canonical grant rules. Restricting the list adds one
independent requirement to that asset. Removing this restriction leaves all
classification, folder, lineage and captured history requirements in force.
Sharing membership supplies access keys; it does not add project capabilities.

Saving recipients queues a durable application job. The dialog shows progress,
cancel and retry. A cancellation rolls back unpublished changes; batches already
committed remain part of the approved decision. Membership withdrawal revokes
its derived keys immediately. The worker checks the current initiating person,
project authority, decision revision and lease before publishing each batch.

Only an interactive person with the project's sharing capability and current
content admission may edit recipients, or the owner of an item in their own My
files (see My files). Administrator status does not supply an
implicit content clearance. The dialog asks for acknowledgement before removing
the current person.
The same project's sharing job remains observable and controllable after that
person loses content access. Each decision retains its complete recipient
snapshot and authenticated actor in private audit storage.

The project-bound sharing API signs the exact asset, operation, current revision
and requested recipient identities. It derives a global administrator's tenant
scope from the admitted project before applying the ordinary operation reader;
it cannot replace an already selected tenant. Directory results and durable job
responses are scoped to that asset and contain no protected content or private
job payloads.

## Administration

The Access Control admin area has these pages:

- **Dimensions:** scope dimensions and markings, with who has authority over
  each.
- **Rules:** classification rules and grant rules in one list, each with a
  preview of how many records or people it affects before it is saved. Aggregate
  release rules also show the metric, population, audience, privacy controls,
  approving authority and release status. Source details and impact previews
  require the corresponding access; a preview cannot bypass a release check.
- **People:** any person's roles, keys and clearances, each with the rule that
  gave it.
- **Check access:** pick a person and a record (or open any page "as" that
  person) and see whether they see it, and which rule decided. Every rule
  change shows the people and records it will add or remove before it is saved.
  For a benchmark, explain the result audience and release rule separately from
  access to its inputs, without exposing restricted lineage to the viewer.
- **Who sees what:** per person, how many records of each kind they can open
  right now, read from the same rows row security enforces, with each record's
  one-line reason. It also lists access changes agents drafted, with their
  review, live confirmation and revert.

The grant rule editor's project permission list shows each capability's key,
such as `project.member.manage`, beside its description.

## Changes drafted by agents

An agent can propose any access setup change, not only presets: dimensions,
keys, classification rules, grant rules, roles, member roles and person-record
links. It drafts the change through the SDKs, MCP or the in-app agent. A person
with authority approves it in one click. Nothing changes until then.

- **Reading the setup.** One document describes the project's whole access
  setup, with every rule in plain English.
- **Drafting.** A draft is validated with the same schemas and checks the
  admin routes use, by running it inside a savepoint as approval would and
  rolling it back. A draft that fails names the operation that failed. A valid
  draft is stored as a pending change with an approval card. An idempotency
  key makes a retried draft return the first one. Drafts are made on behalf of
  a person: a service account cannot draft, because no person would answer
  for the change.
- **Preview.** The access worker computes who will see what after the change,
  without writing it. For each person and kind of record it stores the count
  before and after, the exact records gained and lost, and a fingerprint of the
  records they will see. Warnings flag a person who loses everything, an
  administrator being restricted, a rule that matches no records and a rule
  that gives nobody access.
- **Approval card.** The card reads in plain English, for example "Theo
  Harlan will see 12 of 240 patients, up from 3". It lists what each rule starts
  or stops doing and shows the warnings. For any person it lists their records
  with a reason for each, and for any record it lists who can open it, both
  marked with what the change gains or loses. Approval is held until the
  preview is ready.
- **Approval.** Only a signed-in person with `access.rules.write` approves,
  rejects or reverts. The routes call `accountable_actor`, which refuses API
  keys and service accounts, and they are excluded from the public API. The
  generic card answer and dismiss are refused for these cards. The whole
  change applies in one transaction as that person, with the same authority
  checks as the admin routes, and every audit event is written in that
  transaction.
- **Inputs of data-reading rules.** A rule that reads record content counts
  only content a person approved, so a linked-record grant ("clinicians see the
  patients they treat") gives nobody keys until then. Approving a change that
  creates or changes such a rule, or changes person-record links, also approves
  what the rule reads: the records as they are today, and each active mapping
  that produces a relationship the grant follows, including its later syncs
  until someone changes the mapping. The card says so for each rule. A rule saved earlier without approval is
  approved with the `approve_rule_inputs` operation, and reverting withdraws
  exactly the approvals the change made. The setup document reports each
  rule's input approval state, and the live "who sees what" check flags every
  data-driven grant that gives nobody a key, with the reason, such as "no
  approved input yet".
- **Rejection.** Rejection closes the card and leaves no rule, key, role or
  membership behind.
- **Revert.** Revert undoes the whole change as one unit, in one transaction,
  from the inverse operations recorded at approval. Keys and dimensions the
  change created are removed after the worker has reapplied the rules that
  used them. A key that records once carried stays in place, because past
  record access still refers to it. It gives no one access, and the change
  says so in plain English.
- **Confirmation.** After approval, the who sees what view compares each
  person's live records with the approved preview's fingerprint and reports
  any difference. While rules are still being applied it says so instead of
  reporting a mismatch.

The same reads are open to agents (`access.check` for spot checks and the live
view, `access.rules.read` for the setup), so an agent can check its own draft
before asking a person to approve it. See [SDKs](../api/sdks.md#access-changes)
for the calls.

## View as

A person with `access.rules.write` can see a project exactly as someone else
would. A strip on every page says "Viewing as Theo Harlan, read only", with
End, a switcher between saved personas and, for a person who may read branches,
a choice of Main or a branch. The view opens on the branch the administrator is
working on and keeps its own choice. Access control has a **View as**
tab, and each person on an access change's approval card has a "View as
Theo Harlan now" button.

- **Who.** A real person, seen with their own role, groups and records. A
  real guest of a published app. Or someone who does not exist yet: a
  hypothetical member given a role in the project and, if wanted, groups,
  linked records and verified claims, or a hypothetical viewer of a published
  app (a relative, a patient) given linked records and claims. A guest, real
  or hypothetical, is always viewed through a published app, which opens in a
  new tab as that viewer.
- **The same row security.** Every session reads under its own id, never the
  viewed person's. The access worker writes that id's rows in
  `principal_visible_tuples`: for a real person or guest, a copy of their own
  rows; for a hypothetical person, the access tuples their facts earn through
  the enabled grant rules, input approvals and key matching every real person
  goes through. The database policies then filter the session's requests
  exactly as the person's. No grant, link, membership, guest or user row is
  written. Keys a rule would create for a value nobody holds yet are matched
  to stand-ins and never created. The rows are removed when the session ends,
  and every ended or expired session's rows are removed when the next one
  starts or ends. A real person's role and groups still decide what the
  screens offer them.
- **Never past your own clearance.** A session never shows a marked record
  the administrator who started it is not cleared for, whoever is viewed.
  Viewing as a cleared person, or as a hypothetical person given claims that
  earn a clearance, is not a way around marking authority. Such records are
  left out, and the strip says how many: "3 marked records are left out
  because you are not cleared for them."
- **No tenant authority.** Viewing as an administrator shows what they see in
  the project, never their tenant administration.
- **Personal items stay personal.** An item shared with named people, and
  everything in a person's My files, stays theirs alone, as it does against
  administrators everywhere else. Tuples that need a per-item sharing key are
  never copied into a session, and the owner-only My files policy hides
  those folders because the session's id is nobody's. The side-by-side
  counts include such items, since a count names nothing.
- **Ready in about a second.** Starting a session queues its preparation on
  the worker's own `access_interactive` queue, so it never waits behind
  scheduled tasks or other access work on `maintenance`. A published app's
  tab opens at the click and says "Opening <app> as <person>…", whether the
  preparation is still waiting for a worker, and why it failed if it does.
- **A snapshot at start.** What a session can open is computed when it
  starts. If rules or grants change while viewing, start again to see the
  new state.
- **Drafted changes.** A session shows access as it is. A drafted change can
  reclassify records, which the database only learns when the change is
  applied, so no session could show it exactly. The approval card lists
  exactly what each person would open after the change, record by record, and
  its "View as" button shows what they open today.
- **Read only, everywhere.** Every request of a session runs as the viewed
  person. Reads pass, as do the read-only operations a client sends as POST,
  such as the history of a set of records in Lodge or in a published app.
  Any other write, and any export or download, is refused with "You are
  viewing as Theo Harlan, so you cannot change anything." The database
  transaction is read only as well, so a write the request check did not
  foresee fails there instead of landing. Images, videos, file links and
  event streams cannot send the session's secret, so they name the session
  in a `view_as` query parameter instead. The server honours it only on a
  read, signed in as the person who started the session.
- **Never answered from the browser's cache.** Every API answer depends on
  who asks, so one without its own caching rule is marked `no-store`, and
  every API answer varies on the session's header. An answer to the session,
  including the refusal once it ends, is never served for the administrator's
  own reads of the same address. A browser that kept such a refusal before
  this rule asks the server again instead of showing it.
- **Audited.** Starting and ending a session are audit events. Every request
  a session makes is recorded with its method, path and query, and whether
  it was refused, including a refused attempt to use a session that has
  ended or is someone else's. The **View as** tab lists each session with its
  requests. A reader of that list sees the names of only the linked records
  they can open themselves.
- **Yours alone.** A session is started from a signed-in browser, never an
  API key or service account. Its secret is handed to that browser tab once,
  only its hash is stored, and a request presenting it must come from the
  person who started it. A published app opened as a viewer carries the
  secret in the address fragment, which is moved into the tab and removed
  from the address at once. The app runs as the viewer only after the tab
  confirms, signed in, that the session is that person's, and the strip names
  whoever the server says is viewed. Sessions last two hours, and stop at once
  when the person who started one is deactivated or no longer holds
  `access.rules.write`.
- **Saved personas.** A project keeps up to 50 named personas. Saving checks
  the persona exactly as starting a session does, including that every linked
  record is one the administrator can open, so a persona never reveals a name
  they could not read. Choosing up to eight personas counts, side by side,
  how many records of each kind each can open, from the same rows the
  database enforces.

## Persona checks

Correct rules are not enough on their own. What people open also depends on
how data is marked and linked, and on the code that applies the rules. So
every saved persona is checked continuously, and the **Persona checks** tab
in Access control shows the result.

- **What is counted.** For each persona and each kind of record, what it
  opens, computed on the access worker from the same rows and grants the
  database enforces, exactly as the side-by-side counts are. Kinds of record
  no rule restricts are counted too when an expectation names them, or when
  a persona was accepted opening only some of them, because removing the last
  rule on a kind of record opens it to everyone.
- **Expectations.** An administrator with `access.rules.write` can give a
  persona expectations per kind of record: opens none, some, all, or at most
  a number ("Front Desk open no invoices", "a clinician opens at most
  40 patients", "No access opens no patients"). A broken expectation fails
  the check, names the records that break it, and is never cleared by
  accepting changes. Only fixing access or changing the expectation clears it.
- **Accepted snapshot and drift.** The first check accepts what each persona
  opens. After that, a change is drift: a persona that opened none now opens
  some, one that opened all now misses some, or one that opened some lost an
  accepted record or gained a record that already existed. A record created
  since follows whatever the rules give it, so it is not drift. A deleted
  record never is.
- **Explained drift.** Drift in a kind of record that an access change
  touched, approved or reverted by a person after the accepted snapshot, is
  explained: it becomes the accepted snapshot and is listed with the change
  that caused it.
- **Routine drift.** Whoever confirmed the sheets and rules already decided
  that their data gives and takes access, so its ordinary movement is not
  asked about again. Once a later check still finds it, drift becomes the
  accepted snapshot by itself when a recorded change to a link, a record or a
  value the rules read moved every record in it, no rule was edited and no
  other grant given or removed in the same window, and it is small. Small
  counts everything accepted this way in seven days, or since a person last
  accepted a change: at most 10 records or a tenth of what the persona opened,
  never more than it opened nor more than 100, keeping at least half of what it
  opened, and never a first kind of record (`routine_drift.py`). A link follows the records it
  joins. The tab lists what was accepted this way for seven days, with the
  tables that caused it, and each is audited as
  `access.persona_checks.routine`. This decides only whether anybody is
  asked: access already follows the data, and no change is held back.
- **Drift a person looks at.** Any other drift fails the check until a person
  with `access.rules.write` accepts it: a sheet that moves far more than
  usual, a rule edited outside an approved change, a grant that changed, or a
  move nothing recorded explains.
  Accepting names the exact problem reviewed, so a check that found something
  new in between is refused instead of accepted unseen.
- **When it runs.** After access work for the project (record
  classification, grants, rule applies and removals, sharing, source
  propagation, input approvals) once every rule has been applied everywhere,
  never in between. After every release, once a day, when expectations
  change, and on request.
- **Alerts.** A failing check notifies, in app, everyone in the tenant who
  holds `access.check` and can open the project, once per distinct problem.
  The notification names personas and counts only. The records are on the
  Persona checks tab, which needs `access.check`, because what a persona
  opens reveals how records are classified.
- **Where waiting changes show.** Changes nobody approved are counted the way
  the tab groups them: personas whose access moved the same way, on the same
  records, are one change. A person who holds both `access.check` and
  `access.rules.write`, and so can review and accept them, sees that count on
  the project's Setup and Home pages as a card that opens the tab, on the
  Setup entry of the project sidebar, on the Access control entry of the admin
  navigation, and on the Persona checks tab itself. Everyone else sees none of
  them. The setup answer carries it as `unapproved_access_changes`.
- **Naming each record.** The tab names every listed record for the person
  reading it, at read time. The persona-checks read returns, per readable
  entity, its name, the title and fields its type's summary card chose, its
  short property values, and the records it is linked to. The tab picks the
  title and a few facts from those with the record card's own rules
  (`entityDetailFacts.ts`): the card's title, then the record's name, then a
  title or subject property, and the card's fields or else the card's facts,
  dates first. Every record links to where it opens. A record with no name of
  its own reads as "Unnamed" plus its type and those facts, never as a bare
  type label. Row-level security decides all of it: a record the reader
  cannot open carries only its kind, and a linked record or relationship the
  reader cannot open is never named or counted.
- **Why each record moved.** Every drifted record says what opens it now,
  as a short list of ways read from the grant rules, never a key's stored
  name: "People who treat Corin Walden", "Editor or Viewer role", "A match
  for the rule ...", "All Patient access (admin-level roles)". Then what the
  persona has in that dimension ("Treats: Tamsin Marsh, Bastian Crewe"),
  what they lack ("Doesn't treat Corin Walden", or "Has none of these"),
  and a same-named record they hold instead, said once as a possible
  duplicate with a link to it. It then names the one recorded change that
  moved it since the snapshot was accepted: a sync that removed or archived the record a key
  stands for, a link ended or made between that record and this one or the
  persona's own record, a grant removed or given, a rule edit, or a value a
  rule reads. A link counts wherever the rules follow it: an organization that
  opens through its invoices' athletes names the invoice linked to one. A
  record made since the snapshot is named as new, and one released by
  confirming its sheet names the sheet. The change names when Lodge observed it, the sync or person
  that made it, and links to the synced table at its row or to the access
  rules. Records moved by one cause are listed together under it. When
  nothing recorded explains a record, the tab says where it looked, never a
  record's unrelated history.
- **Changes made while a record was held.** A held record counts as it was
  accepted, so what moves it shows only when the hold ends. For each
  held record the accepted snapshot keeps, in `held_from`, the start the search
  had before the hold, and causes are looked for from there too. An access rule
  or persona edited, or a grant given by hand, at any time since then means a
  person is asked, whichever change is named. When neither
  window holds the cause, the latest earlier requirement change that gave this
  persona the other answer is named with its own date. That one, and any cause
  that is only the likeliest, always waits for a person.
- **Where the causes come from.** Hard deletes and in-place rewrites keep no
  trace of their own, so database triggers (migration 0961) append one row
  to `lodge_private.access_change_evidence` per ended input: a relationship
  or bundled tabular link removed (with the mapping and source row that made
  it), a record archived, a record's access requirement replaced (with the
  one it replaced), and a key or dimension a principal stopped holding from
  every source, checked at commit. Each row carries `observed_at`, when
  Lodge saw the input end, never a date the fact stopped holding in the
  world. Grants a membership or role change withdraws and its refresh gives
  back net to nothing when explained. Evidence starts when the migration
  ran: a snapshot accepted before then says that what moved it was not yet
  recorded. A requirement is recorded whichever way it was set. Until migration
  0974 only updates that named `access_tuple_id` were, which an access pass
  over records does not, so what moved a record before then may not be known.

## Required verification

Alongside the access and lineage contracts, aggregate contracts must prove:

- Visible-record metrics exclude hidden rows and properties before every
  calculation, and empty visible sets never expand to the project population.
- Joining or aggregating ordinary restricted records requires every input's
  access, including independent requirements in the same dimension.
- Approved audiences can read a released benchmark while direct reads,
  drill-through, source search, exports and agent tools still withhold inputs.
- Unapproved rules, substituted metrics or sources, unauthorized audiences,
  cross-project identifiers and cross-tenant identifiers are refused.
- Repeated observations from one individual cannot satisfy a minimum distinct
  cohort size. Small cohorts, dominant contributors, complementary totals,
  overlapping queries and revealing changes between releases fail closed.
- Revocation and source-policy changes invalidate cached results, server-held
  exports and published result reads, including new download requests.
  Cancellation cannot publish a partial release.
- Every release has complete private source lineage, approval and privacy
  evidence, with no restricted identifiers or suppressed counts in viewer
  responses, errors, logs or previews.

## Library: Google Drive interactions

Complete record downloads require access to the whole object and every included
property. Legacy embedded policies are checked before enqueueing and again by
the transfer worker; an inaccessible value refuses the transfer rather than
producing an archive with redacted substitutes. Policies on absent properties
do not withhold unrelated content.

The project Library becomes a folder browser that behaves like Google Drive.
Each item below is an exact match of Drive's behavior.

**Layout**
- Left rail: the Library folder tree and the person's My files tree, with
  Shared with me, Recent, Starred and Trash under them.
  On a phone it is closed until the person taps Folders, then opens over the
  files.
- Main area: breadcrumbs, then the current folder's contents in list or grid.
  Folders are listed before other items in both views.
- Right: the details panel, toggled with the info button. It shows details and
  activity for the selection.

**Selection**
- Click selects one item. Cmd/Ctrl-click toggles an item. Shift-click selects
  the range from the last clicked item.
- Dragging a box from empty space selects everything it touches. Holding
  Cmd/Ctrl while dragging adds to the selection.
- Clicking empty space clears the selection.
- When anything is selected, the toolbar is replaced by the selection bar:
  count, Share, Download, Move, Delete, Copy link, More.

**Opening**
- Double-click or Enter opens an item. A folder opens in place. Other assets
  open in their own page.

**Right-click**
- Right-clicking an item selects it first if it was not selected, then shows
  the menu for the whole selection: Open, Share, Copy link, Move to, Add
  shortcut, Star, Rename, Make a copy, Details, Download, Move to trash.
- Make a copy and Add shortcut appear for asset kinds where the operation has
  useful, defined semantics. Implementation difficulty alone does not remove
  a useful operation. Copies preserve applicable restrictions and provenance;
  shortcuts check access to the target and cannot widen it.
- Each Library item lists the complete transfers its type supports
  (`transfers`). The menu, the clipboard copy and keyboard commands offer only
  those, and transfer admission enforces the same declaration.
- Right-clicking empty space shows the New menu for the current folder.

**Complete copies and downloads by kind**

A complete transfer never redacts. A person who cannot read every row, column,
property or included child is refused, both when the transfer is queued and
again by the worker that reads the content.

- **Data tables.** A download holds `table.json` and every row of the current
  version in `rows.parquet`. A copy goes through the governed table copy
  publisher: each row keeps its tuple and signed provenance, each column keeps
  its requirement, and the copy derives from the source in lineage.
- **Spreadsheets bound to a table or an imported document.** A copy keeps
  referencing the same governed source instead of snapshotting it, so later
  reads and syncs run through that source's reader as the person opening the
  copy. The copy records the same binding lineage as a newly created workbook,
  so the source's requirements follow it. The copier must be able to read the
  bound source. A download holds the authored workbook and the complete bound
  source. A workbook whose bound source was deleted has no complete content and
  is refused.
- **Models.** A download holds the configuration, the current authored source,
  every version with its bundle, manifest and environment lock, every run with
  its manifests, metrics, telemetry and stored outputs, releases, model card
  revisions and dataset links. Each run's inputs must be readable, because its
  outputs derive from them. Serving deployments and inference requests are
  runtime state and are excluded.
- **Model workspace.** A download holds every model in the selected branch with
  its complete history. It is the project's single shared workspace and has no
  copy.
- **Publications.** A download holds the published snapshot as the publication
  reader returns it. A publication is the immutable citation of one published
  snapshot, so it has no copy. Publishing the source again creates another.
- **Conversations and operation runs** download as their complete records.
  Neither has a copy: a conversation is a private session record and an
  operation run is execution evidence.
- **Ontology records and tabular mappings** download but do not copy. A record
  represents one identity or fact, and a mapping is a version of its table's
  mapping.
- **Network projections** are generated caches. Copy or download their mapping
  or network workspace instead.

**Drag and drop**
- Dragging items onto a folder in the list, the tree or the breadcrumbs moves
  them. The target folder highlights while hovered, and hovering on a closed
  tree folder opens it after a short delay.
- A drag shows a badge with the item count.
- Dropping files from the desktop anywhere on the page uploads them into the
  current folder, or into the folder they are dropped on. Dropped folders keep
  their structure.
- A move that would change who can see the items asks for confirmation and
  says how (for example, "Moving 3 items to Payroll adds the PII marking").

**Rename and create**
- Rename, from the menu or its shortcut, edits the name in a small dialog
  with the current name selected.
- New: Folder, File upload, Folder upload, then every asset kind that can be
  created. A new folder prompts for its name and is created in the current
  folder.

**Moving, trash and undo**
- Move to opens the folder picker at the current location.
- Every move, rename and trash shows a toast with Undo. `Cmd/Ctrl+Z` undoes the
  last one.
- Trash keeps items for 30 days. Restore returns them to their original folder.

**Keyboard**
- Arrow keys move focus, Shift+arrow extends the selection, Cmd/Ctrl+A selects
  all, Enter opens, Delete moves to trash, Escape clears, `/` focuses search.
- The full shortcut set is Drive's own published list (shown in Drive with
  `Ctrl+/`). Each shortcut and each interaction above is checked side by side
  against Drive in a browser before release.

**Sharing**
- Share opens one dialog for the whole selection: people and groups with
  access, which dimension keys and markings apply and where each comes from
  (this item, its folder, its sources), and a Check access field to test a
  specific person.

**Search**
- Search covers the whole project, with filter chips for type, owner and
  modified date. Each result shows its folder path.

**Loading and scale**
- Lists are virtualized and stay smooth at tens of thousands of items.
- Skeleton rows while loading. Counts load after the rows.

## Rollout order

Each step ships complete and leaves the system correct.

1. **Access tuples in the database.** Tuples, visible-tuple sets, policies on
   every table listed above, the system pool, fail-closed empty principal,
   definer search functions, the pgvector and asyncpg changes, and contract
   tests. With no rules configured, every tuple is empty and nothing changes for
   users.
2. **Rules, dimensions and grants.** Classification and grant rules, sign-in
   claims, linked-record grants, property restrictions, the four admin pages,
   and removal of subject scopes, marking assignments, `__lodge_policy__` and
   audiences, with their data migrated. Define aggregate release rules,
   authorities, result audiences and disclosure controls alongside these rules.
3. **Data tables, files and lineage.** The single table reader with row and
   column filtering, the blob gate, propagation across every asset kind, and
   declassification. Ship visible-record aggregation and the complete approved
   benchmark calculation, release, audit, revocation and privacy gates.
4. **Apps as the viewer.** Viewer reads in published apps, guest principals,
   tile audiences, and personal metrics alongside approved shared benchmarks.
5. **Folders and the Library.** The folder tree, placements and inheritance,
   and the Drive interactions above.

### Background viewer analytics

Large graph metrics are computed as the requesting viewer on a governed connection.
A signed private receipt binds the request, tenant, branch, projection, operation,
and public-disclosure context. Editable job filters cannot establish that authority.
Publication signs the exact metric batches and complete population summary; results
remain private until the job succeeds. Changes to graph inputs, holds, rules, grants,
or account and membership authority invalidate both publication and subsequent reads.

Metric selections contain at most 5,000 entities. Complete community and type counts
are retained privately and exposed through pages of at most 1,000 entries, with exact
totals and continuation metadata. Queued, failed, cancelled, and stale requests return
no metric payload.


### Retained model history reviews

Migration 0758 records complete original run and version rows and their content
digests before reviewing missing snapshot receipts. Reviews use the original
person's governed connection and retained source hashes, and preserve every
original model, input, version and run. A review is dated when it occurs; it
never claims that a historical execution captured evidence it did not capture.

Historical table rows normally must match authenticated current row identities.
For a baseline project with no access tuples, converted scopes or legacy marking
keys, its exact retained inputs can keep their original project-wide scope.
Reads still require all current project tuples and current source access. Derived
versions inherit these review bindings. New unsigned subjects have no baseline
and remain unavailable. Changed originals, missing sources and denied reads are
recorded individually in the private review audit and are never certified.

Migration 0760 also reviews history whose creation predates the project's first
access tuple and rule. It preserves the dated scope proof, rejects prior legacy
scope assignments and column markings, and requires the reader to hold every
current project tuple. Original schemas remain readable under that review even
when current table columns have changed. Histories created under existing rules
retain exact row and source requirements.

Legacy managed packages are reviewed only when their retained manifest and
environment hashes match the saved version pins and the manifest identifies
the exact artifact hash and size. Standard training-table bindings retain their
implicit datatable kind throughout admission and subsequent reads.

Subsequent reads of reviewed project-wide history validate the signed receipt,
source admission, current schema markings and complete current project clearance
under the metadata fence. They reuse the receipt's immutable input evidence rather
than scanning historical table files again. The initial review still checks the
original bytes, and new executions still capture complete input evidence.

The Models workbench fetches history when a pane needs it and displays each pane
when its required requests finish. The
model card does not wait for run history, runtime catalogs or compute capacity;
revision history and version choices show their own loading states. Overlapping
refreshes share pending requests and discard results from an older selection.

### Model serving and prediction outputs

A deployment and each inference request keep an immutable admission binding:
the initiating person, project, branch, exact model version, original input
requirements and operation targets. A worker restores authority from this
private signed evidence and rechecks current access before provider actions.
Changing a public request row cannot change its authority. Missing original
evidence returns an actionable conflict; create a new deployment or request.

Completed inference bytes are sealed before publication. Stored predictions
and idempotent replays check the current reader before and after storage reads.
If access changes during a provider call, the result and its actual cost are
retained privately; the response is withheld. Deployment controls remain
available for stopping resources, with protected progress and errors withheld.

Prediction tables receive their original read and export requirements before
either a native or Iceberg head advances. Repeated predictions preserve one
stable output table with separate transactions. Ontology writeback applies the
same requirements to the exact output properties; saved operation results and
events also recheck their original inference association. Internal reads do
not require export permission, and removing a source rule does not discard the
requirements attached to an earlier result.

### Shared packed graph artifacts

Packed graph artifacts contain only records whose read, aggregate and embed
requirements are open, including both endpoints of every logical relationship.
A viewer's grants do not widen these shared bytes. Pending classification and
holds exclude unresolved inputs before counts, placement-reason summaries,
community metrics, and render arrays are computed. Geographic placement totals
and relationship totals describe this same shared population.

Whether a project's graph reads can differ between callers is answered by
`lodge_project_has_graph_restrictions(project_id)` (migration 0862). It is true
while an entity, relationship or graph projection of the project carries an
effective requirement, a graph contribution or operation-only requirement exists,
a graph property is protected or holds merged protected values, a bundled
relationship carries its own requirement or is unresolved, a record is held, or a
classification rule is enabled. Rows derived from those records (profiles,
property values, coordinates, claims, time series, provenance and projection rows)
take their requirement from the parent, so the parent probes cover them. Access
tuples are never deleted, so `lodge_project_has_access_tuples` stays true after
every record is opened and for tuples that govern only files, documents, tables or
pipelines. Graph readers (shared artifacts, public app and embed packed graphs,
placement and relationship totals, window ranking, entity facets) ask the graph
probe. The response cache fence and system-worker profile summaries keep the
project-wide probe, because their reads also cover non-graph assets. The function
keeps the project-wide probe's tenant check: a project outside the stamped tenant
answers false.

Runtime readers enter the canonical project capability gate before receiving a
short-lived signed transaction and projection proof. The SQL member source checks
that proof without exposing restricted identifiers or private requirements. Shared
artifact identity also includes the private graph and admission clock, so an
operation-only restriction invalidates previously packed bytes. Entitled records
and exact caller-admitted metrics remain available through the governed graph API
and its private background analysis jobs.


Read-protected properties also exclude their owning records from shared packed
projection mirrors, matching the canonical mirror policy for both entitled and
unentitled readers. This does not change governed record/property reads or
unprotected time-series access.

Warm binary reads validate the private admission clock with a constant-size
principal cache tag and reuse exact population counts published with the artifact. They neither enumerate projected graph rows
nor hash a principal's visible-tuple set. The existing private journal compactor
bounds the clock history. A missing artifact or exact count on a projection above
256 nodes or 2,048 relationships uses the persisted artifact worker, with the same
progress, cancellation and retry surface. No approximate count is returned while
preparation is pending. Display windows retain metrics for the complete admitted
population rather than recomputing scores over the displayed subset.
