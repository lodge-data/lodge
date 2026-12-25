# Connecting accounts and choosing access

**Connected accounts** includes **Connect account** to start the shared setup
flow. When provider sign-in needs configuration, authorized organization
administrators can select **Set up** directly in that flow. The provider
walkthrough saves credentials for the current project’s organization and returns
to account sign-in with the selected access intact. Other users see which
administrator setup is needed.

App actions and approval failures show a persistent **Connect account** prompt
when their declared service connection is missing, expired, or lacks required
permissions. Select that action to open the shared setup flow for the required
service, project, and access. Closing the wizard returns to the prompt so it can
be reopened. Selecting **Cancel** cancels the waiting action; navigating away
clears it. Explicit connector setup opens the flow directly. The action’s inputs
remain in place. Cancelling sign-in does not create an action proposal.
After connecting, the proposal records the chosen account and follows its normal
approval rules. QuickBooks and Gmail actions reuse a sole permitted connection;
when several are available, the user chooses.

Automation steps offer **Connect account** or **Change account** in the step
modal. Running a step checks its connection first. After changing
accounts, review the step and run it explicitly; reconnecting never replays a
possibly completed write. Scheduled steps without sufficient connection access
stop as blocked, with the connection requirement recorded on the run. Repair the
connection in that step's modal before starting another run.

Connection access is checked again at approval, execution, and worker dispatch.
Revoking access after an action was proposed cannot leave its local effects or
resulting state applied. Reconnecting an unexecuted action preserves its inputs
and clears its approval; the user must review the selected account and approve
again. A worker that loses access records **Needs connection** and fails without
sending the request. It is not automatically retried after sign-in.

Action adapter configurations and automation node configurations can declare
`connection: {connector_type, actions}` for service dependencies. Built-in service
adapters infer their requirements; explicit declarations can add permissions but
cannot weaken them. The runtime determines unattended use. A local-only action
cannot declare an external connection and report a remote write as complete.
Only a confirmed adapter result is success; queued work remains in progress.

The shared setup walkthrough guides account sign-in, source selection, access,
and review. Public data sources need
only a source selection. OAuth providers open their own sign-in page; customers
do not enter client IDs, client secrets, refresh tokens, or callback URLs.

For Gmail, Google Drive, OneDrive, Notion, QuickBooks Online, HubSpot, Salesloft,
Airtable, and GitHub,
Lodge uses the deployment's registered OAuth app unless the organization has
explicitly configured its own. Provider app registration and verification are
operator responsibilities. An unavailable app shows an actionable sign-in error;
the connector is not presented as ready.

Drive folders, Gmail labels, Airtable bases, and installed GitHub repositories
are selected by name after sign-in. Resource lists expose **Load more** when the
provider has another page. Notion's consent screen selects pages; QuickBooks'
consent screen selects the company. Services without delegated sign-in retain
only their required credential fields, or users can select an account already
shared with their project. Public sources never require account credentials.

Wherever a key is entered, on the Connections page or in an automation step,
users can choose **Use a key already saved in this project** instead of typing
it. The picker lists active connections of the same type in the project by
name, limited to those the user can see and whose login they may use. Choosing
one hides the key fields. When that connection uses a shared login, the new one
uses the same login and access. Otherwise the key is copied into a new login
that can serve only the user or this project, never other projects or the whole
organization. The server copies the key without sending it to the browser. When
a type needs a key and exactly one saved key exists, the picker starts on it. The
server refuses a source connection from another project, of another type, or
one the user cannot read.

A key for a source addressed by URL (HTTP Dataset, an API base URL) belongs to
the host it was saved with. The same key can serve another path or query on that
host, so one provider key can feed several of its endpoints. Any other host, port
or scheme is refused with "This key can only be used with" and the saved host.
Host case and a spelled-out default port do not count as a different host. A
host spelled with non-ASCII letters must use its `xn--` form. The way the key is
attached to the request (header, query parameter, prefix) must stay the same.
Where the path itself picks what the key was shared for, such as an Epicor
query or an iCloud address book, the whole URL must match. The same rule applies
to a shared login every time its key is used, not only when a connection is
created.

## Ownership and sharing

Every new authenticated account is private by default. Its owner can choose:

- **Only me:** only that person can use the provider credentials.
- **Selected projects:** members with connector access can use the account
  within those projects and its saved resource selection.
- **Organization:** an organization administrator can make the account
  available to projects in that organization.

Sharing does not copy credentials. Each project binding references one encrypted
account. Read access, allowed write operations, selected resources, and unattended
use are separate controls. Gmail sending and each supported QuickBooks, HubSpot,
or Salesloft write operation require explicit permission. A provider's OAuth scope can be
broader than these Lodge permissions; Lodge still checks its narrower grants
before executing an operation.

A personal login runs its owner's own automations unattended: a scheduled,
live or event-started run of a pipeline its owner owns acts as them, so it uses
the login as they would. Only the login's owner can create, change, schedule or
resume a pipeline that syncs it, so nobody, administrators included, can lend it
to work its owner did not set up. Automations anyone else owns require shared
project/organization access and **Let pipelines use it unattended**. Attributing
a scheduled job to a project owner does not grant background consent. Account
owners must remain active and retain access to the destination project.

Imported assets follow the destination project's access rules. Making a
connection private does not remove data already imported into a shared project.

## Change or revoke access

On the project's **Connections** tab, select a connected account to open its
settings. Its owner can update keys and passwords, reconnect through the
provider, or edit access. Reconnecting updates the existing account and preserves
its project bindings; it does not create another data source. If access changes
while provider sign-in is open, restart sign-in against the updated account.

Saved secrets are never displayed. Replacing credentials on an account with a
project data source uses that source's saved configuration and connection test.
An account without a data source saves credentials without contacting a provider;
add a data source to test it. Shared users see the account and its status, while
sign-in and access changes remain owner-only.

The owner-only `GET` and `POST /api/connectors/accounts/{account_id}/credentials`
endpoints require `project_id`, interactive sign-in, matching tenant, project
content-write permission, and project compliance policy. POST uses the same
write-only credential and sign-in-setting schema as connector credential rotation.

Open **Manage connected accounts** from connector setup. Owners can reduce write
permissions or change sharing when they retain project content-write access.
Owners with connector-read access can disconnect their own accounts; organization
administrators can revoke shared accounts. Additional resources or write
permissions require reconnecting and reviewing consent. Disconnect erases the
stored credential and prevents future use through all project bindings.
Revocation never exposes provider credentials.

QuickBooks disconnect also revokes the Intuit authorization before erasing the
stored tokens. If Intuit is unavailable or rejects the request, the account is
kept so the owner can retry; Lodge reports the failure rather than claiming a
successful disconnect.

Organization connection policy controls whether personal connections, sharing,
write operations, and unattended use are allowed. Owners can narrow those limits.
Policy changes apply on subsequent credential use, including existing bindings.
Legacy project credentials retain their existing project access until explicitly
reconnected; the migration does not guess their owner or widen their audience.

OAuth setup state expires after ten minutes. The browser receives an account ID,
never provider tokens. Expiring GitHub, Airtable, Google, and Microsoft account
tokens refresh in the backend, with refresh-token rotation saved under the account
lock. QuickBooks uses its existing locked token-refresh and idempotent write path.

## Operator setup

Configure and verify the deployment OAuth applications before offering sign-in.
The existing [OAuth app administration](oauth-apps.md) flow supports optional
organization-owned registrations. GitHub uses a GitHub App with read access to
Issues, Pull requests, and Metadata. Enable Issues write permission for issue creation. Install it on the repositories the organization
will offer to users. Airtable requests `schema.bases:read` to catalog bases and
`data.records:write` when the connection allows record changes. No write capability is implied for
read-only source adapters.

Provider setup keeps registration instructions, redirect URLs, scopes, and client
credentials together on one screen. Copy values or enter credentials in the order
the provider requires, then save. Saving returns to account sign-in with the
chosen connection access preserved.

For QuickBooks, start in Intuit Developer **Workspaces**, open the workspace's
apps, and select the app. Add Lodge's callback under **Settings → Redirect URIs →
Production**. The older portal uses **Production → Keys & OAuth → Redirect URIs**.
Save the URI in Intuit; it is separate from a homepage or webhook URL. Obtain the
same app's production/live client ID and secret under **Keys & credentials**
(**Keys & OAuth** in the older layout). Complete Intuit's production requirements
if those keys are locked. Sandbox credentials only work with sandbox companies.
See [Intuit's OAuth guide](https://developer.intuit.com/app/developer/qbo/docs/develop/authentication-and-authorization/oauth-2.0).
