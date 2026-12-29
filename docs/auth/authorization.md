# Authorization: roles and capabilities

Lodge answers one question at every gate: **may this principal perform this
operation on this resource?** The vocabulary that question is asked in is
*capabilities*, and a *role* is a named set of them.

## External agent access guidance

A session uses one organization at a time. Check `tenant_id` on `GET /api/auth/me`
before selecting a project. Each organization grants its own roles. An API key
stays bound to its organization when the browser switches.
The account that set up a self-hosted instance belongs to no organization, so its
key acts in the one that owns the projects the key may use, and `tenant_id` stays
`null`. If those projects span two organizations, issue a key limited to projects
in one of them.

Project roles and data access are separate controls. Built-in Viewer, Editor and Admin roles and tenant-defined
custom roles grant individual capabilities. A project can define its own engagement role, such as a reviewer.
Grant only the capabilities needed for the person's actual workflow; a role name alone does not establish
permission to upload, review, change schema or merge.

Credential scopes such as `write:documents` narrow an API key or MCP connection. They do not grant the
corresponding project capability. Record sharing, folder requirements, verified data scopes, sealed markings and
project policy still apply. Opening an app does not grant permission to edit the app or its data. A custom role
can hold `pipeline.run` to execute explicitly approved app triggers without pipeline-editing authority. An
administrator must enable `allow_app_runs` on each allowed webhook trigger; this does not expose other training
or manual triggers. App run status and cancellation are confined to the initiating person.

A published app may read other projects only when their own managers allow it. The publisher needs
`project.read` on each source project, and someone with `project.member.manage` on that project approves the
request in that project. Approval is a person's decision in the source project: do not approve it for the
publisher or treat a pending source as readable. See [Source projects](../api/public-apps.md#source-projects).

A viewer of a published app holds built-in viewer capabilities, but they never open document content:
the viewer reads a document's pages and cited quotes only when the app releases that document as evidence,
and only while the publisher still reads it. See [Agent publishing guidance](../api/public-apps.md#agent-publishing-guidance).

A relationship can link records of two projects in one organization. Creating one needs `ontology.data.read` on
the project that owns the other record, not only `project.read`. A caller who cannot read that record does not
see the relationship, so two people can get different answers from the same project. Before reporting a link as
missing, check the caller's access to the other project.

`GET /api/auth/me` describes the effective calling credential. A credential
restricted to named projects deliberately has `is_admin: false`, even when its
human owner is an administrator. This confines the credential; it does not
demote the account. Do not infer the person's account-wide administrator status
from that flag. Credential scope approval and project confinement are different
controls. A resource's `can_manage: false` means this connection cannot manage
that resource; it does not prove the person lacks authority in their ordinary
Lodge session.

An item's sharing can also name who may change it. With **Everyone in this
project can view; people added below can edit**, or a restricted share whose
recipients are viewers, a person outside the item's editors can still open and
use it (run a pipeline, request a model's predictions, take an app's actions)
but every change to that item returns 404: editing or pausing the pipeline or
a function it runs, changing, training, releasing or deploying the model,
editing or archiving the app, and commenting on, tagging or pinning the item.
A copy of the item does not keep the original's editors. Report a 404 on an
item the person can open as an editor restriction; do not retry it.

My files is private storage for each person inside each project. It is not a
branch. Branches govern proposed data changes; folders and sharing govern who
can see and change assets. Denying merge permission does not by itself deny otherwise
authorized writes to Main.

Branch reviews follow the project's live record rules: inaccessible changes are
not named, and reports that could identify them are withheld. A mapping approved
as a rule input on a branch is limited to that branch and needs a new approval
after it is merged to Main.

A person confirms once, signed in, a sheet that access rules read. The
confirmation lasts through every later sync, new columns, a pause, a rename and
rule edits that read the same content. A rule edit that only reads one more
property of the records it selects asks again for the sheets that write those
records, not for the others. One that only leaves out more record types asks for
nothing. It is needed again only when the sheet writes
something else, a rule reads something else that sheet could write, or whoever
confirmed it no longer holds the authority. Do not tell a person to confirm on every sync, and
do not confirm for them.

Record-level access, project roles, membership and person-record links can be
changed by an agent through an access change set, with a person approving it.
Read the whole setup with `get_access_setup`. Draft dimensions, keys, rules,
roles, member roles and person links as one change with `draft_access_change`,
which needs the `write:access` scope and checks every operation exactly as an
approval would. Check the draft yourself before asking: `get_access_change`
returns, per person, how many records of each kind they see before and after,
and warnings such as someone losing everything, an administrator being
restricted, a rule that matches nothing, or a rule that closes records to
everyone. Each warning has a `severity`:
`serious` when someone loses access they had, `review` when it only asks for a
second look. `explain_change_for_person` and
`explain_change_for_record` give one-line reasons both ways. Each rule in the
setup and in a draft's preview has a plain-English `description`. When any one
of several keys opens a rule's records, it also has an `outline`: a heading and
the list of those keys. Show people the outline or the description, never the
rule definition.

A rule's field path reads a record as Lodge loads it. An entity's or
relationship's own values sit under `properties`, so a property named
`artcc_id` is `["properties", "artcc_id"]`, not `["artcc_id"]`. A draft refuses
a path whose first step is no field of the records it reads, and the error names
the path to use. A path that exists but finds no value on a record leaves that
record openable by nobody. The preview reports it as a serious
`rule_closes_records` warning with the rule and how many records it closes, and
`explain_change_for_record` says a rule found no value on it. Correct the path
or the data before asking a person to approve. A person approves,
rejects or reverts the change in Lodge. Those three operations are not
available to API keys or MCP. After approval, `start_who_sees_what` with the
change's id confirms that what people can open matches the preview. Service
accounts cannot draft access changes, because a draft is made on behalf of a
person who answers for it.

A classification rule with `properties` restricts only those fields of the
records it selects, and its requirement is derived per record like any other
rule. To let everyone who opens a patient see the record while only that
patient's clinicians read `diagnosis`, use two dimensions: one rule opens each
patient with its own key or a shared key such as `front_desk`, and a second
rule with `properties: ["diagnosis", ...]` requires the patient's own key in a
separate dimension that only clinicians are granted. A reader without the field's
key gets the record with those properties absent, never masked; search,
filters, counts and sums over the field skip the values they cannot read, and
the record still appears everywhere else. An app or API change to a field the
caller cannot edit on a record they can open returns 403 with code
`field_not_editable` and the refused fields; do not retry it as a missing
record. The person check in Access control lists each protected field of a
record as Visible or Hidden, and the persona comparison counts, per protected
field, how many opened records each persona reads it on.

To show a person what someone else would see, point them to **View as** in
Access control, or to the "View as" button beside each person on an access
change's card. View-as is a signed-in, read-only session for people with
`access.rules.write`. It is not available to API keys, MCP or service
accounts. To show an app that way, give them the link
`get_app_preview_link` returns with `view_as`: it opens the app, on a branch if
you name one, and starts the session as the signed-in person who opens it. Use
`get_access_change` and `start_who_sees_what` for the same
answers as data. Persona checks (expectations per persona, drift from what
was accepted, and alerts) are signed-in only too. Point a person to
**Persona checks** in Access control, where each record a persona gained or
lost names what moved it: a sync, link, value, new record, grant, rule or
persona edit, or a sheet somebody confirmed. When only the likeliest cause is
known it is named and a person is still asked; a change from before Lodge
recorded it can have none. Small changes that come from confirmed data are
accepted without asking and listed there for seven days; only unusual,
unexplained or uncertain ones wait for a person. See
docs/auth/data-access.md.

Sharing administration and other grants are configured in Lodge's signed-in
administration and Library controls. Their absence from an MCP tool list does
not mean Lodge lacks them. Use the access
and library instruction topics to explain these limits. Do not invent an
intern role or claim an account's effective permissions without inspecting
its configuration. To let a group use protected work without changing it, the
documented pattern is a group with a project role, plus an editor restriction
on each protected item (see docs/admin-panel/users-and-projects.md). Check the app's actual upload and review operations and
the scheduled training job's inputs before claiming that reviews feed training.

Access dimensions and their keys belong to the organization, and each project
reaches a dimension by the name that project uses. A draft that creates a
dimension creates one private to its project, so two projects can both name a
dimension `pii` without sharing it. Combining several projects' dimensions into
one organization-wide dimension (see `docs/auth/data-access.md`) is an
administrator action in Lodge. It is not available to API keys or MCP, and an
agent cannot draft it.

## Capabilities

A capability is a dotted name for one thing a principal may do, such as
`project.read`, `ontology.data.write`, or `project.member.manage`. The catalog
lives in `backend/core/authz/capabilities.py` and is the single source of truth.

Capabilities have **no ordering**. There is no "higher" capability, and no rank
to compare: a gate asks whether a capability is in the principal's set. When a
principal holds two roles, the sets combine by union.

Each capability declares a `grade`:

| Grade | Meaning | Which built-in role gets it |
|---|---|---|
| `read` | Observe something | Viewer, Editor, Admin |
| `write` | Change project content | Editor, Admin |
| `govern` | Change who can reach the project, or the schema it runs on | Admin |

Adding a capability to the catalog needs no migration and no data change: role
capability sets are JSONB, and the built-in roles are composed from `grade` in
code. A new `write` capability therefore reaches every tenant's Editor
immediately, and never widens a role a customer wrote by hand.

A capability that no gate enforces is a lie told to an operator, so the catalog
grows together with the gates that check it.

## Roles

A role is a row in `role_definitions`:

- **Built-in roles** (`viewer`, `editor`, `admin`) exist in every tenant. Their
  capability sets are computed in code, and the row stores `[]`; a database
  CHECK enforces that so the two cannot drift. They cannot be edited or deleted.
- **Custom roles** are authored per tenant and store their own capability list.
- **Engagement roles** are custom roles with a `project_id`. They can be granted
  only inside that project, which is how one customer engagement defines
  `Case Reviewer` without every other project inheriting it.

Every role also stores two derived values, recomputed on every write:
`public_label` preserves compatibility for older clients that understand only
member/admin, while current role selectors display the exact role name;
`grants_project_read` keeps project listing to one query instead of resolving
capability sets per project.

Deleting a role that grants still point at is refused, with a count of what is
in the way. The foreign key is `ON DELETE RESTRICT`, so the database would
refuse regardless; the service turns that into a message an operator can act on.

## Tenant role grants

`tenant_role_grants` grants a role across a whole tenant, to one user or one
group. This is the revocable replacement for the `users.is_admin` boolean as a
source of *tenant* administrative authority: an operator can grant user
management without also granting security configuration.

**System operators are not represented here.** Their authority stays with
`is_system_admin_request` - `is_admin` with no tenant, ambient or otherwise -
which is the cross-tenant boundary and must not become a row that anyone inside
a tenant can grant. Migration `0439` seeds a tenant-wide `admin` grant for every
existing `is_admin` account that *has* a tenant, and deliberately none for
those that do not.

The admin UI resolves `GET /api/auth/me/admin-access` without a project tenant
override and caches that answer for the signed-in principal. Opening the user
menu inside a project must not cache that project's scoped authority as the
account's global authority: doing so hides Tenants, the tenant configuration
picker, and project tenant moves after returning to Admin. Ordinary project
requests retain their tenant scope; tenant-bound administrators retain their
home tenant and never gain system-operator access.

Service accounts cannot hold a tenant role. Their principal id lives in
`service_accounts`, a different table from `users.id`, so the foreign key refuses
it and the resolver returns an empty set for them.

## Data policy is written in capabilities too

An ontology object or property can carry an access policy naming the capability
required to read it: `ontology.data.read`, `ontology.restricted.read`, or
`ontology.sensitive.read`. The redaction engine
(`backend/modules/ontology/policies/`) takes the caller's **capability set** and
tests membership. It has no notion of a role, and a contract keeps it that way.

That matters for per-engagement access more than anywhere else. Under role ranks,
"may read restricted fields" was `editor`, which also meant "may change project
content" - there was no way to grant one without the other. As capabilities they
are separate, so an engagement can define a role that reads sensitive fields and
edits nothing.

Older policy blocks were authored as `min_role: viewer|editor|admin`. Those
translate on read to the three capabilities above. A value that cannot be
understood coerces to the most restrictive capability, because a block nobody can
parse must never be the reason data is disclosed; a block naming no requirement at
all takes the permissive default, because it is not claiming one.

## Mandatory data markings

Capabilities answer what a role may do. Mandatory markings independently answer
whether a person is cleared for specific classified data. An entity, relationship,
or one of their properties can carry one or more tenant-defined markings. A caller
must be eligible for every blocking marking; holding Admin does not substitute for
clearance.

Each marking chooses which disclosures it blocks: interactive reads, exports,
public embeds, agent context, and aggregates. The gate asks the dimension for the
surface being served, removes object-level denials before counts and pagination,
redacts property-level denials before derived summaries are built, and prevents a
classified property from influencing server-side filters. Missing principals,
including public and service-account reads, hold no clearances and fail closed.

Markings follow persisted entity and relationship lineage when `propagates` is
enabled. New edges propagate immediately in either write order, and a bounded
five-minute reconciliation task repairs drift and removes only robot-owned orphan
assignments. Manual classifications are never retracted by reconciliation.

Every decision identifies the marking ID, code, and version evaluated, along with
a stable reason code. Agent and interactive entity-list surfaces persist complete,
value-free decision evidence in the hash-chained audit log. Classification,
declassification, authority, clearance, vocabulary, role, and tenant-role-grant
mutations also require a durable audit event in the same transaction.

## Opening a project

A principal can open a project when its resolved grant includes `project.read`.
Nothing else counts: a grant without `project.read`, however much else it holds,
resolves to no access, and holding every capability of some built-in role is
not required. A custom role narrower than Viewer - a field role without
`asset.read.content`, say - therefore reaches exactly the routes its
capabilities cover and gets a 404 from the rest.

Every project route names the capability it needs. Routes gated only by
`verify_project_access` pass it as `capability=` (for example
`asset.read.content` on DataTable previews), and a contract refuses a call that
names none.

A route that changes something needs a capability that changes something. The
legacy write routes keep the read capability for what they touch and add their
area's write capability: `ontology.schema.write` to replace the ontology schema;
`asset.write.content` to upload, delete, or re-schema a DataTable, write
reports, upload documents, create or change network mappings, control ingest
jobs and pipeline runs, and purge a connector's synced data; `branch.write` for
DataTable branches; `publication.create` to mint a DOI. Viewer, the role
ordinary members hold, therefore does not reach them; a member who should change
content is granted Editor. Saved views are the exception by design: anyone who
can see the gallery saves and removes their own views, and changing another
member's view needs `asset.write.content`.
`test_mutations_are_not_read_gated` refuses a new mutating route whose gates are
all read-only unless it is listed with a reason, such as a POST that only
queries or a change to the caller's own state.

An operation type's `approval_policy.required_role` is read as a grade of
operation authority: `viewer` needs any operation capability, `editor` a run
capability such as `operation.run.propose`, and `admin` `operation.type.write`
or `operation.rule.write`. The action itself still needs its own capability.

Two more policy keys narrow who may decide a pending run of one operation type.
`operation.run.approve` stays required; these only take authority away.

Cancelling a run needs `operation.run.cancel`, with one exception: the user
who filed a run may withdraw it while it is `pending_approval`, holding only
`operation.run.propose`. That covers a run their own chat agent filed, since
the agent proposes as that user (`proposed_by` is the user,
`proposed_by_kind` is `agent`, and the conversation is recorded as the run's
`agent_action` provenance). It does not cover a run an operational rule firing
or a managed pipeline run proposed under the user's name, and it does not cover
an agent's output held in `pending_output_review`: that output comes after
approval, so rejecting it is a review decision that needs
`operation.run.cancel` and the approver policy like anyone else's. The rule is
re-checked under the run's row lock, and the `cancelled` event records
`withdrawn_by_proposer: true`. A withdrawing proposer without
`operation.run.read` gets back only the run's `id` and `status`. A caller
refused a run action who can see the run (`operation.run.read`, or its
proposer) gets `403` naming the missing capability; a caller who cannot see it
gets the non-disclosing `404`. The agent's `control_ontology_operation` cancel
follows the same rule.

- `approver_roles`: a list of role references, each a role definition id or a
  role key (`po_owner`, `admin`). Every entry must name a role that exists in the
  project, either tenant-wide or defined for that project, or the operation
  type write is refused with `422`. When set, approving, rejecting (cancelling a
  pending run someone else proposed) and requesting revision need a listed role
  held in the project directly, through a group grant, or as a tenant role.
  The proposer withdrawing their own run while it awaits approval is not a
  review decision and is not gated. A refusal is a `403` naming the allowed
  roles.
- `allow_self_approval`: default `true`. When `false`, the user a run was
  proposed by cannot approve it. That includes a run the user's own chat agent
  proposed, since the agent acts as that user. A run created by an operational
  rule firing or a managed pipeline run is exempt, because automation proposed
  it and the attributed user did not; the exemption is checked against the
  firing or pipeline run itself, never against the caller-supplied
  `proposed_by_kind`. For an agent's output held for review, the user who
  launched the agent cannot approve it either, unless that launch was the same
  automation acting under the proposer's name, and the proposer cannot approve,
  reject, or send back that held output.

Both keys also govern agent output. An `agent_task` operation type with
`review_agent_output: true` holds what its agent reports in
`pending_output_review`, and approving, rejecting, or requesting revision of
that output is a review decision under the same rules. Approving it writes the
reported values in the same request, so it also needs `operation.run.execute`,
and it must name the `review_version` the reviewer read (`409` if the run has
changed since). Editing held values is part of the decision: it needs
`operation.run.approve` and passes the same approver check as approving. The
agent's operation-run control tool and App Workspace app code are refused every
decision and edit on held output: a person has to review it. Run reads hide
parameter values from callers who cannot read the target, and name deciders
only from the run's tenant and project members, with an email fallback only
for callers who can approve. See
[Automation](../capabilities/automation.md#agent-task-operations-and-output-review).

System administrators and project owners get no implicit override. For matching
they hold the built-in `admin` role, so they can decide only when the policy
lists `admin`. When no listed role can act, the recovery path is editing the
operation type's policy, which needs `operation.type.write`.

A successful decision records what was checked on its `approved`, `cancelled`,
or `revision_requested` event: `approver_roles`, the `matched_role`,
`allow_self_approval: false` when it applied, and `approver_source`
(`system_admin` or `owner`) when an administrator matched as `admin`. An
approval of agent output also records `review: "agent_output"`. Run reads
from the list routes and the single-run decision routes carry `can_approve`, so
review surfaces hide decisions the caller would be refused. They also name who
decided: `approved_by_display_name` for the approval to run, and
`output_reviewed_by_display_name` for the person who approved or rejected an
agent's output, resolved in one batched lookup per page of runs. The approvals queue,
bulk review, App Workspace SDK, and the agent's operation-run control tool all
go through the same check.

`strongest_builtin_role_within` converts a capability set back to a role name for
the operation decision record's `caller_role` label. It is lossy for custom roles
and must never make an authorization decision.

## Verified data scopes

Verified data scopes answer a third, independent question: which governed rows
belong to this user? Configure them in **Admin → Access Control → Data scopes**
in three stages:

1. Select a project entity type and the property or verified identifier claim
   that carries its identity. Pair it with an identity namespace. One entity
   type has one authoritative source for a namespace.
2. Verify each user's identity value in that namespace. The value is normalized
   with the same namespace rules used by ontology identity resolution.
3. Apply the entity type and namespace boundary to a concrete project role, then
   select the operations it restricts: read, write, export, embed, agent, and
   aggregate.

Once a dimension is active for an entity type, a caller in the named role sees
only entities whose assignments all match their active verified bindings. A row
with no assignment fails closed. A derived row carrying multiple student
identities is visible only to a caller bound to every identity, so a cross-student
aggregate cannot be mistaken for either student's own row. Counts, facets,
pagination, maps, operation queues, exports, embeds, and agent ontology queries
apply the boundary before returning data.

Assignments are derived from the configured property or valid identifier claim.
Canonical registry writes update them immediately, valid identifier claims
create them transactionally, and identity changes or revocations remove stale
authorization rows in the same database transaction. Entity lineage propagates
assignments to derived entities. The reconciliation job repairs drift, reports
coverage and mixed-scope records, exposes progress, and supports cancellation.

Built-in Admins and project owners hold `ontology.subject_scope.bypass`; their
existing agent and workspace behavior is unchanged. Other roles with an active
agent boundary receive only subject-aware ontology querying plus explicitly
granted web and kernel tools; raw shell and unscoped project tools are absent
from the model manifest. Capabilities, workspace audiences, markings, compliance
gates, and verified data scopes all compose by intersection.

## Capabilities are not API scopes

They are different axes and both must hold:

- An **API scope** (`backend/core/auth/scopes.py`) narrows a *credential*. It
  exists so an admin can issue a CI key that only reads projects, even though
  the same human can do more from their browser.
- A **capability** describes a *principal's authority* in a tenant or project.

Do not unify them. One is enumerable per credential at issue time; the other is
resolved per project, per request.

## Workspace audiences

A project role establishes the maximum authority a principal may exercise in a
project. A workspace audience can narrow which of those principals may discover
and open one particular workspace. Audiences never add a capability: adding a
Viewer to an app audience lets that person see the app but does not make the
app editor, rename action, or IDE available.

App, document, network, ontology, spreadsheet, transform, and workflow
workspaces support audiences. An unrestricted workspace inherits project
visibility. A restricted workspace is visible only to listed people, groups,
or roles. Project administrators bypass the list so a mistaken empty audience
cannot permanently orphan a workspace. Branch working copies inherit the
audience of the corresponding Main workspace.

The same decision is enforced by direct routes, project workspace lists and
counts, search and facets, thumbnails, conversation tabs, and agent tools. A
denied workspace is returned as not found instead of revealing that it exists.
The agent cannot recover it from a stale tab or a known UUID.

Set an audience from the workspace action menu with **Workspace audience**.
This control appears only for a principal with `asset.share.override`. Select
**Restrict workspace visibility**, add people, groups, or roles, then save.
Clearing the restriction restores inherited project visibility.

Workspace audiences do not replace data policy. Publications keep their own
personal/organization/public visibility model, and entity or property
classifications continue to use mandatory markings.

## Agent authority

The agent uses the same resolved authority as the rest of Lodge. Its available
manifest is derived from these project capabilities:

| Capability | Agent effect |
|---|---|
| `agent.use` | Start or continue agent chat |
| `agent.tool.read` | Register read-only project and workspace tools |
| `agent.tool.write` | Register tools that change project content and decide operation runs (approve, cancel, execute) |
| `agent.web.use` | Register web retrieval tools |
| `agent.shell.use` | Register the shell tool |

Filing an operation proposal is the one exception to the write gate:
`propose_ontology_operation` is registered for a caller with `agent.tool.read`
(or `agent.tool.write`) and `operation.run.propose`, because a proposal only
creates a pending run that a person must decide. Deciding runs through the
agent (`control_ontology_operation`) still needs `agent.tool.write`, plus the
action's own `operation.run.approve`, `operation.run.cancel`, or
`operation.run.execute`; withdrawing the user's own proposal while it awaits
approval needs `operation.run.propose` in place of `operation.run.cancel`. Subject-scoped
callers get neither tool.

These gates compose with each tool's ordinary domain capability and the target
workspace audience. Granting `agent.tool.write` does not grant
`spreadsheet.write`, for example; both must hold. A role without
`agent.shell.use` has no shell tool in its manifest rather than a shell that is
merely instructed not to use certain paths; its delegated tools are then
direct tools the model finds with `tool_search` instead of shell SDK
commands. A role without access to a
workspace cannot list, read, mutate, or navigate to it through agent tools.

The built-in Admin role retains the complete existing tool registry, shell,
and execution behavior. Agent delegation only filters less-authorized roles;
it does not introduce an alternate administrator agent architecture.

API-key authentication rejects disabled human owners, deactivated service
accounts, and keys bound to a different tenant from their current owner.
Legacy keys without a tenant continue to use their owner's tenant.

Agent tool execution refreshes retained API-key credentials before dispatch.
Revoked, expired, rotated-past-grace, frozen, or deleted keys cannot start another
tool call. Deactivated service accounts are rejected. Project allowlists can
only narrow during a run. Removing a scope stops the retained run; authenticate
again to start a new run with the remaining scopes. Expanding a key's scopes
does not expand a run already in progress. These checks preserve permitted
shell computation and tools while keeping credential authority current.

Revocation governs subsequent calls. It cannot erase data already delivered or
undo an operation that passed authorization before revocation.

## Operator procedure

Built-in roles are seeded automatically when a tenant is provisioned. A tenant
with no roles cannot have members at all, because every grant points at a role
row, so if you are restoring or hand-building a tenant, seed them with
`backend.modules.permissions.role_definitions.seed_builtin_roles`.

To define a custom role, choose the smallest capability set that lets the person
do their job. Prefer adding one capability over granting Admin: Admin includes
every governing capability, which means changing membership and the ontology
schema, not just reading more data.

Use **Admin → Access Control** to define roles, data scopes, and data markings. A project role
with no engagement selected is grantable in every project in the tenant; selecting
an engagement confines it to that project. Grant project roles from the project's
Members page, including group access. Tenant-scoped roles are granted directly to
people or groups from Access Control. A system operator must select the tenant at
the top of Access Control before reading or changing any of these settings; every
request from that surface is then bound to the selected tenant.

For a marking, appoint separate authorities for granting clearance, classifying
data, and removing classifications. Clear the people or groups allowed to receive
the data, then classify an entity, relationship, or property by its record ID. A
sealed classification requires a different authorized user as second approver for
removal.

## Tenant setup example: education research

Use the following sequence for a tenant that contains school and student data:

1. Provision the tenant, configure SSO or invitations, and create groups that
   match durable organizational units such as `Platform administrators`,
   `Research team`, `School A staff`, and `School B staff`.
2. In **Admin → Access Control**, keep tenant administration in a small custom
   tenant role. Do not give research users tenant-user, role, security, or
   marking-authority capabilities merely so they can use project workspaces.
3. Create project roles such as `Research builder`, `Research reader`, and
   `School reader`. Select capabilities by section. A reader normally needs
   project and asset read capabilities plus `agent.use` and
   `agent.tool.read`; omit all write, web, and shell capabilities unless the
   research protocol requires them.
4. Grant roles to groups from **Admin → Groups** (a group's **Project access**)
   or from the project's **Members** page. Group grants are easier to audit and
   revoke than one-off person grants. A group belongs to one organization and
   can be granted only that organization's projects.
5. Build administrative workspaces with the built-in Admin role. For every
   workspace that contains governance or cross-school information, open
   **Workspace audience**, restrict it, and grant only the administrator or
   research-builder groups. The UI, direct API, search, tabs, and agent all use
   this same decision.
6. Define mandatory markings for sensitive categories such as student records,
   protected demographics, or restricted research cohorts. Assign marking
   authority separately, grant clearance to the approved groups, and classify
   the affected entities or properties. Choose `blocks_agent` when the data may
   not enter model context even for otherwise interactive users.
7. In **Data scopes**, define a student identity namespace, map the `Student`
   entity type's stable student-ID property or verified identifier claim to it,
   verify each student's login against their student ID, and apply the boundary
   to the `Student` role for every dimension. Define an analogous school
   namespace and boundary for school-scoped personnel when their access is wider
   than one student but narrower than the project.
8. Run reconciliation and do not enable the role for real users until every
   governed entity type reports zero unresolved records. Investigate mixed-scope
   derived records deliberately; they require every constituent identity.
9. Issue service-account/API keys only for integrations. Give the service
   account the maximum allowed scope set and narrow each key further; runtime
   authority is the intersection. Human browser sessions continue to use roles
   and capabilities rather than API-key scopes.
10. Test with a real account for every role. Confirm that hidden workspaces are
   absent from project lists and search, edit controls are absent, direct URLs
   return not found, the agent manifest contains only expected tools, and
   marked and out-of-scope data is redacted or denied. Test another student's
   known UUID, search, counts, maps, operation history, exports, embeds, and
   agent prompts rather than relying only on the main table view.

Project tenant moves execute in the system worker's owner connection, in one
transaction. The destination project stamp precedes its child rows. A private,
transaction-bound move record admits tenant-only restamps without changing
access identities, requirements or grants. Runtime request connections cannot
establish this record. Cancellation or any failed statement rolls back the
project and all child rows together.

A role with `asset.upload` can create new files and promote its own uploads,
without `asset.write.content` or permission to edit existing shared assets.
Use the same authorized `folderId` for `uploadFile` and `promoteFile` when a
video and its source file need a shared destination.

App processing triggers run on Main because their shared ingress ledger is
operational state on Main. Call `listPipelineTriggers` before uploading so an
unsupported branch is rejected before a large transfer. File uploads retain
their normal branch scope; run status remains confined to its branch and caller.
`listFileUploads` and `listPipelineRuns` list only the caller's own sessions and
runs.
