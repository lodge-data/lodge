# Project read in Postgres

Reading a project is enforced by Postgres as well as by the application. A
person who cannot open a project cannot read its records through any query,
including a query that forgets to check the project.

Three inputs decide whether a row is returned to a person:

1. **Tenant.** The row belongs to the caller's tenant (or to a project with no
   tenant).
2. **Project.** The caller can read the row's project.
3. **Access tuple.** The row is open, or the caller holds the keys its access
   tuple asks for. See [Data access](data-access.md).

The first and third were already enforced by row-level security. Project read
was checked only by `verify_project_capability`, so a path that read across
projects without that check returned the open rows of every project in the
tenant. The second input closes that gap.

## Who can read a project

`principal_readable_projects(tenant_id, principal_kind, principal_id,
project_id)` holds one row for each person and project the application's
resolver admits, kept equal to `resolve_project_authz` for `project.read`:

| Source | Reads |
|---|---|
| Tenant administrator (`users.is_admin`) | Every project of the person's tenant, and legacy projects with no tenant. A deployment administrator with no tenant reads every project. |
| Project owner | The project. |
| Project member whose role reads | The project. |
| Member of a group that holds a reading role on the project | The project. |
| Tenant-wide role that reads, held directly or through a group | Every project of that tenant. |
| Built-in `tenant_admin` role, held directly or through a group | Every project of that tenant, as `users.is_admin` does. |

A role reads when its `grants_project_read` column is true, the same derived
column project listing uses. A person never reads a project of another tenant,
whatever rows say. Service accounts hold no project membership and have no rows.

Triggers keep the table current inside the transaction that changes an input:
project members, group members, project group grants, tenant role grants, a
role's `grants_project_read`, a person's `is_admin` or tenant, and a project's
owner or tenant. Changes that can remove access serialize behind one advisory lock, so two
concurrent revocations cannot each leave the other's grant in place. Changes
that only add access take no lock. Revocation takes
effect on the next statement. Revision `0818` backfills the table in one
set-based pass and the access contract fails if an input loses its trigger.

The table is small (people times readable projects) and read by its primary key
`(principal_kind, principal_id, project_id)`. The runtime role cannot write it,
and a person sees only their own rows.

## The policy

Every record table with a `project_id` column carries a second restrictive
policy, `lodge_project_read`, beside `lodge_record_access`:

```sql
(project_id = ANY (ARRAY(
    SELECT project_id FROM principal_readable_projects
    UNION ALL <the projects of this transaction's tenant capability receipt>
    UNION ALL <the approved source projects of the publication named in
               lodge.viewer_publication_id>
    UNION ALL <the project named in lodge.viewer_project_id>))) IS TRUE
```

The array is an InitPlan built once per statement, and `IS TRUE` keeps it a filter on
the rows an index scan found instead of a reason to choose another index. It is never written as
`IN (SELECT ...)`, which the planner hashes on every rescan and which made
index probes look as costly as a full scan. A contract fails any policy that
uses that form, and a planner test shows the policy leaves the identity
resolution, layered merge and cohort plans unchanged. Tables whose `project_id`
can be null (documents and files outside any project, history snapshots) keep
those rows under their own policies. The same expression guards writes, so a
person cannot create a row in a project they cannot read.

Tables with no project column of their own carry the same policy through
their parent, in one of two shapes chosen by the parent's size:

- **Parent array** for small parents: document chunks and elements (parent
  `documents`), projection nodes and edges (`network_graph_projections`) and
  network workspace entities (`network_workspaces`). The policy is
  `fk = ANY (ARRAY(SELECT parent.id FROM parent))`. The parent's own policies,
  this one included, decide which ids the array holds, and the subquery runs
  once per statement as an InitPlan, with no probe per child row. A per-row
  probe measured 3.2x slower reading the 2M edges of a projection and 2.6x
  slower joining nodes to entities, and its inflated cost estimate pushed the
  planner into worse scans.
- **Parent probe** for `entity_timeseries_cache`, whose parent `entities` has
  millions of rows, so an array of every visible id does not fit. The policy
  probes the entity's primary key once per row. Measured on 2M cache rows, a
  1000-entity batch is within noise and a whole-project read costs up to 1.6x,
  which the cache's existing property-mirror policy already dominates.

Entity tombstones carry the project policy directly.

The indexed cohort probe (`lodge_indexed_timeseries_candidates`) runs as its
owner and repeats the policies by hand, so it checks project read as well, and
its policy fingerprint pins the digest that includes `lodge_project_read`.

Worker and system connections use a role the policies do not apply to and read
as they always did. Work done for a person runs as that person and is limited
to the projects they read.

## Tenant reports without project read

A person who holds a tenant capability but is a member of no project, such as
`tenant.asset.manage`, still gets the tenant's per-project reports. Those reports
read through database functions that return only counts, bytes, names and
statuses, never record content:

| Function | Capability | Used by |
|---|---|---|
| `lodge_admin_storage_footprint()` | `tenant.asset.manage` | `/api/admin/storage-footprint` |
| `lodge_admin_asset_health_summary()` | `tenant.asset.manage` | `/api/admin/asset-health` |
| `lodge_admin_asset_health_exceptions(limit)` | `tenant.asset.manage` | `/api/admin/asset-health/exceptions` |
| `lodge_admin_project_asset_counts()` | `tenant.settings.read` | `/api/admin/projects?view=full` |

Each function verifies the capability in SQL before it reads anything: the stamped
person must be a user who is an administrator, or hold the capability through a
tenant role grant (direct or through a group) in the stamped tenant, or hold the
built-in `tenant_admin` role. Anyone else gets error 42501. This matters because
project SQL and Python tools run arbitrary statements as the runtime role and
could otherwise call a definer function for counts. The functions apply the
record policies by hand (access tuple, hold, pending refresh), so a restricted
record is left out as before. The asset inventory is rendered from the
application's own per-kind selects into
`backend/migrations/sql/0818_tenant_admin_aggregates.sql`; a contract fails when
an asset kind is added until `python -m backend.migrations.tenant_asset_inventory`
writes it again.

## Tenant capability receipts

Routes that report on or change the tenant's records for a holder of a tenant
capability, who is a member of no project, read every project of the tenant through
a receipt. A route opts in with `require_tenant_capability("tenant.x",
read_tenant_records=True)` (or `require_access_observer` for the access-administration
pickers). After the capability check passes, the server signs a short-lived assertion
(`lodge-db:tenant-capability-read`) for the person, the stamped tenant, the capability
and the current database transaction, and registers it with
`lodge_authorize_tenant_capability_read`. The function refuses a payload that is
unsigned, tampered, for another person, another tenant or another transaction, or for
a capability the person does not hold now. It stores a receipt keyed by backend pid and
transaction in `lodge_private.tenant_read_receipts`, a table nobody else can read.

The project-read policy adds the projects of a valid receipt to its once-per-statement
array (`lodge_tenant_read_projects()`), so the cost is one InitPlan, not a lookup per
row. The receipt lasts for that transaction only and stops at the next statement if the
person loses the capability. A capability revoked after the route's own check refuses
the next transaction's receipt, and the request answers the same 403 the check gives. Each transaction a request opens registers its own receipt,
so a route that commits in batches keeps its reach. Record policies (access tuples,
holds) still apply, and a receipt never crosses tenants. A receipt for a tenant reads that
tenant's projects only, not a legacy project with no tenant. Only a deployment administrator's
receipt, with no tenant in scope, reads every project. Agent SQL and Python tools run
as the runtime role and cannot sign, so they cannot obtain a receipt.

Routes that only need counts (the four reports above) use the aggregate functions
instead and never read records.

## Viewers and sessions

A viewer of a published app and a person inside a view-as session read a
project because of the publication or the session, not membership. The request
names that project in the principal, and `access_settings` stamps it as
`lodge.viewer_project_id`:

- every request through a published app (anonymous reader, guest, or a member
  signed in to the app) names the publication's project;
- a view-as session names the project it views;
- agent, SQL and asset reads made for such a caller keep the project
  (`database_principal`);
- an embed token records the project of its publication at issue, and its reader
  names that project; a token with no recorded project reads nothing;
- the read cache refresh, the viewer analysis worker and the linked-records read
  for a viewed guest name the project they work in.

A published app, hosted or external (`lapp_`), may also read *source projects* (revision 0824). The publisher or registrant
declares them in `publication_source_projects` and the source project's managers
approve them. The principal of a request through such an app also names the
publication, stamped as `lodge.viewer_publication_id` (the publication id, or the external app id) beside the publication's
own `lodge.viewer_project_id`. The policy's array adds
`lodge_viewer_source_projects()`, a `STABLE SECURITY DEFINER` function with a
pinned `search_path`, no `PUBLIC` grant, and a grant to the runtime role only.
It returns the sources of the stamped publication and nothing else, and only
when every condition holds at the moment of the read:

- the principal is a `guest`, `public_app` or `user` (a viewer; a service account
  gets nothing) and `lodge.viewer_project_id` is the publication's project;
- the source is `approved`, in the publication's tenant, and so is its row;
- the publication is not revoked and its app workspace is a Main app of the
  publication's project that is not archived;
- the publisher who declared the source is an active user and
  `principal_readable_projects` still holds them for the source project.

Revoking the approval, the publisher losing read, deactivating them, or
unpublishing the app each end the reads on the next statement, with no cache to
expire. The function takes no argument, so a client cannot supply a list of
projects, and a stamp that is not an id reads no source instead of failing the
statement; it returns at once for every caller whose transaction names no
publication, so no other reader's plans change (a planner test pins this). The
application asks the same function for `granted_project_ids` (the publication's
project first, then its sources), so its own checks and the database agree.
`database_principal` and view-as sessions for an app carry the publication too.
The four indexed timeseries probes repeat the same term by hand.

A named project adds to what a member already reads and never reaches another
tenant. No queued job restores a guest or app principal: a job's owner is
recovered from the row that records it, always a person, and a message that
claims a guest or app principal is refused before it runs.

A guest or anonymous app reader whose transaction names no project reads nothing.
There is no fallback term: the test fixtures run as a deployment administrator, who
reads every project through `principal_readable_projects`
(`backend/tests/support/database_fixtures.py`), and a test that needs a guest stamps
its own guest and project.

## Adding a record table

A new table with a `project_id` column and a record policy installs
`project_read_policy.create_statement(table)` in the migration that creates it
(revision 0818 installs `create_statement(table, sources=False)`, the policy as
it was before source projects).
`test_every_record_table_with_a_project_has_the_project_read_policy` lists the
tables that are missing it. Record tables with no project column of their own
(rows derived from a record) are listed in that contract with their parent.
