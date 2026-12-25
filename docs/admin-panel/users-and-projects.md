# Users and projects

## Organization access

In **Admin → Users**, invite the person's existing email to add them to your
organization. Select their projects, roles and groups in the invitation.
An existing account keeps its credentials and display name. No setup link is
issued. Accounts still waiting for password setup must finish it first.
A project administrator can add only active members of that organization.
Deployment administrators manage changes to a shared account's login.

People with multiple memberships can choose an organization in the user menu.
Switching reloads the workspace. A verified custom domain stays bound to its
organization, so switching away opens the Lodge address and may require sign-in.
On API requests, use `X-Tenant-Id` to select an active membership.
`GET /api/auth/me` returns the active `tenant_id` and an `organizations` map
of accessible IDs to names.

## Projects

A project is Lodge's scope boundary: every document, connector,
conversation, entity, and data table belongs to exactly one
project. Operators use projects to isolate different teams,
workstreams, or research contexts.

The Projects page displays names, owners, and project actions before counting
assets and members. While the exact counts load, numeric cells show a dash and
the header shows **Loading counts…**. If counting fails, the rows remain usable
and an error appears; **Refresh** retries the list and counts.

### Creating a project

1. Go to **Admin → Projects**.
2. Click **New project**.
3. Enter a name and description.
4. Click **Create**.

The project immediately becomes available in the project picker
(the dropdown in the top banner).

### Moving a project to another tenant

System administrators can move a project, and all of its data, to a
different tenant: click the exchange icon on the project row, pick the
target tenant, and click **Move**. The project's owner keeps their role
in the new tenant.

The move re-assigns every piece of data the project owns, not just the
project record, so on a large deployment it takes minutes. It runs as a
background job rather than in the request: the dialog shows its progress,
and closing the dialog or the browser does not stop it. Reopening the
dialog re-attaches to the move in flight.

A move either lands whole or not at all. **Stop move** stops it safely, and the
project stays where it was. Only one move per
project runs at a time; asking again while one is in flight shows that
move instead of starting a second one.

### Deleting a project

Click the trash icon on the project row. This deletes the project
and **all data inside it**: documents, chunks, vectors, entities,
conversations, connectors, and data tables. This cannot be undone.
Take a backup first if you might need the data later.

Deletion runs in the maintenance worker. A persistent notification shows the current
phase and file counts; closing the browser does not stop it. Repeated requests
join the active deletion. **Stop** cancels queued work or interrupts the database
transaction before it commits. Once the project records are removed, Stop pauses
remaining file cleanup; it does not restore the project. **Retry** resumes a stopped
or failed job, skipping file removals already acknowledged by the worker. Storage pointers remain in a durable cleanup manifest until all
tracked files and Iceberg warehouse contents have been removed. Native database
tables are dropped in the same transaction as project records. A storage outage is
reported as a failure, never as a successful deletion.


## Users

### Inviting a user

In **Admin → Users**, choose **Invite user**, enter the user's details, and
select any projects they should join. Choose a role for each selected project.
Only projects in the selected tenant that you can manage are listed. The account
and all selected memberships are created together; if a project or role is no
longer permitted, the invitation fails and no account is created. An invitation
can also be created without selecting a project.

You can also invite someone from a project's **Members** page. In **Add
member**, type their full email. If no account matches, choose **Invite as a
new user**, then pick their display name and project role. The account and
the project membership are created together in the project's organization.
When the deployment does not email setup links, the dialog shows the link to
copy and send. This option appears only for people who can invite users in
that organization; other project admins can add existing accounts only.

The dialog also lists the organization's groups. A person added to a group
gets every project role granted to that group, now and later. You can only add
someone to a group whose grants you hold yourself.

### Letting a group use items it cannot change

A group can work in a project while selected items stay changeable only by
the people who maintain them.

1. Before anyone joins, protect the items: in the project's Library, open
   **Share** on each item. Set **General access** to **Everyone in this
   project can view; people added below can edit**, and add the people who
   maintain it.
2. In **Admin → Groups**, create the group. A system administrator first picks
   the organization at the top of the page; a group always belongs to one.
3. Select the group. Under **Project access**, choose the project and a role,
   for example **Editor**, and select **Add**.
4. Under **Members**, type each person's email. Existing accounts are added
   directly. For anyone without an account, choose **Invite**: the account is
   created already in the group, and Lodge emails a password setup link or
   shows one to copy.
5. Creating pipelines is a tenant-wide authority (**Administer pipelines**).
   To let the group create its own, open **Admin → Access Control**, create a
   tenant role holding only that capability, and grant it to the group. Group
   members still reach pipelines only in projects they belong to, and
   protected pipelines stay locked.

Group members can open and use a protected item: run a pipeline, request a
model's predictions, and take an app's actions. They cannot change, train,
release, archive, comment on, tag or pin it, or edit a function that a
protected pipeline runs. They can create and change everything else they
have access to, including copies of protected items. Removing someone from
the group removes this access.

The Users page shows every account in the deployment: local-auth
users and OIDC users alike.

### Accepting Lodge Free requests

Mailbox verification does not provision a free workspace. A system administrator must review and accept the verified
request first. Open **Admin → Free requests**, review the applicant and intended workflow, and select **Accept**. Tenant
administrators cannot see or open this deployment-wide queue.

Operators can also list requests awaiting review through the API:

```shell
curl -fsS -b cookies.txt \
  '<BASE>/api/admin/self-serve-signups?status=verified'
```

Review the applicant's organization, role, team size, country, intended workflow, terms version, and verification time.
Accept the request by its ID:

```shell
curl -fsS -b cookies.txt -X POST \
  '<BASE>/api/admin/self-serve-signups/<SIGNUP_ID>/accept'
```

Acceptance records the system administrator's user ID, email, and decision time before Lodge creates the bounded
tenant, administrator, project, and quota. Lodge then emails the applicant a one-time password-setup link. If delivery
fails, the response reports the error and returns the setup path so the operator can recover without provisioning a
second workspace. Tenant-scoped administrators cannot list or accept these cross-tenant requests.

### Signups by referring app

Below the queue, **Signups by referring app** counts the self-serve signups that arrived through a published app's
"Built with Lodge" badge, per referring organization and app, with how many became an organization. Codes that named
no app are counted together as **Unknown referral code**. Each signup row from the list API also carries its
`referral_status`, `referral_tenant_id`, `referral_app_workspace_id`, utm values and `first_touch_at`.

```shell
curl -fsS -b cookies.txt \
  '<BASE>/api/admin/self-serve-signups/referrals'
```

### Columns

| Column | Description |
|---|---|
| Email | The user's login email |
| Name | Display name (from OIDC profile or manually set) |
| Status | `active` or `inactive` |
| Admin | Boolean badge — set means the user can access the admin panel; unset means a regular user. Stored as the `is_admin` column on the user row. |

### Promoting a user to admin

Click the **ADMIN** badge toggle on the user's row. Admin users
can access the admin panel, manage all projects (not just their
own), and perform destructive operations (delete projects, purge
data, disconnect connectors). Regular users can only see projects
they own or are assigned to.

Use **Admin → Access Control** when the user needs narrower authority. Tenant
roles grant a named set of tenant capabilities to a person or group. Project
and engagement roles are assigned from a project's Members page and can grant
only the capabilities the assigning operator already holds. Built-in roles are
immutable; custom roles that still have grants cannot be deleted.

Access Control also manages verified data scopes and mandatory data markings.
Data scopes bind users to normalized record identities and apply self-row or
organizational row boundaries to project roles across reads, writes, exports,
embeds, agents, and aggregates. Marking eligibility is
independent of role authority: even an administrator cannot read marked data
without clearance for every blocking marking.

In the **Data scopes** tab, choose a project and work through:

1. **Match records**: add a matching rule. The walkthrough asks for a record
   type, its matching field or verified identifier, and the identity type.
2. **Verify people**: select a person, choose an identity type, and confirm its
   exact value. Verified identities apply across the tenant, not only the
   selected project.
3. **Restrict roles**: select a project role and an active matching rule, then
   choose which actions require matching records. All actions are selected by
   default. Review the restriction before saving; it does not grant new actions.

A matching rule alone does not restrict access. An active role restriction
requires a matching verified identity for its selected actions. Unchecked
operations are not limited by that restriction; other access controls still
apply. Use **Edit** to review and change a restriction, including disabling it.
Disabling removes that restriction's matching requirement.

**Refresh record identities** updates record assignments and exposes worker
status, progress, and cancellation. Identity coverage describes matching rule
resolution, not a guarantee that every role has been restricted.

Role capabilities are the tenant-wide authority catalog, so they belong in
**Admin → Access Control**. Visibility for one app, document, spreadsheet,
network, ontology, transform, or workflow belongs on that workspace: use its
**Workspace audience** action to restrict it to selected people, groups, or
roles. The audience only narrows the role's authority and is enforced in the
UI, API, search, conversation tabs, and agent tools. See the
[authorization guide](../auth/authorization.md#workspace-audiences) for the
complete setup and agent capability matrix.

### Changing a member's login email

Choose **Change login email** on a member's row and enter the new address.
Lodge emails a confirmation link to that address. The member keeps signing in
with the current email until they open it, and the change then signs them out
everywhere. Members who sign in through organization OIDC or SAML change their
address with the identity provider instead. See
[Changing a login email](../auth/email-change.md).

### Deactivating a user

Click the trash icon on the user's row. This soft-deletes the
user — their account becomes inactive and they can no longer sign
in. Their data (conversations, entities) is preserved. To
permanently delete user data, you must delete the projects they
own.

### How OIDC users appear

When a user signs in via SSO for the first time, Lodge creates
a user record automatically with:
- Email from the OIDC `email` claim
- Display name from the OIDC `name` claim
- `auth_provider = "oidc"`
- `is_admin = false`

The user shows up on this page after their first login — there is
no pre-provisioning step. To grant admin access before their first
login, you must wait for them to sign in at least once so the
record exists.
