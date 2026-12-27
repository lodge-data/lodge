# Provider sign-in apps

Customers connect through the [account walkthrough](account-access.md): choose
access, sign in on the provider’s website, select resources, and review. They do
not register developer applications or enter client secrets. If sign-in is
unavailable, the walkthrough identifies provider setup as an administration task.

Lodge operators must register and maintain production OAuth apps, callback URLs,
provider verification, and client credentials before offering sign-in. A tenant
administrator can optionally use an organization-owned app instead of Lodge’s
shared app. This is an administrative override, not a customer onboarding step.

## Shared Lodge apps

As a system administrator, leave tenant impersonation and open **Admin →
Integrations → Connector sign-in**. Configure a provider and save its production
client ID and secret. The same wizard opens from a blocked project action.
It explicitly says the registration applies to all organisations.

The pair is encrypted and saved atomically in `platform_oauth_apps`. API and
worker processes read it without a restart. Saving records
`platform.oauth_client.updated` with metadata only. Tenant administrators cannot
change this platform registration. Customers still authorize their own accounts;
no customer tokens or company data are shared by registering one application.

Credential precedence is organisation override, saved platform registration,
then deployment environment. Existing organisation overrides remain in effect.
The secret-health and key-rotation tools include platform registrations.
Google Drive ingestion uses the same saved app registration as sign-in and
provider writes; a shared registration does not require environment credentials.
Legacy explicit Drive client credentials must be supplied as a complete pair.

### Intuit production setup

1. Open Intuit Developer → Workspaces → your workspace → Apps → the Lodge app.
2. Open production **Keys & credentials** (older layout: **Keys & OAuth**).
   Complete Intuit’s app details and compliance assessment to unlock production
   credentials. This is Lodge’s publisher setup, once for the shared app.
   Use `lodgeplatform.com` for the host domain and
   `https://lodgeplatform.com/` for the launch URL. The customer entry URLs are:
   - Connect/reconnect: `https://lodgeplatform.com/connections/quickbooks/connect`
   - Disconnect: `https://lodgeplatform.com/connections/quickbooks/disconnect`

   Both require Lodge sign-in and a project selection. Connect/reconnect opens
   the shared account walkthrough for access, Intuit authorization, source
   selection, and review. Disconnect shows only QuickBooks accounts and asks
   for confirmation before revoking access. Visiting the URL performs no
   revocation. Previously imported data remains available.
3. Open **Settings → Redirect URIs → Production** (older layout:
   **Production → Keys & OAuth → Redirect URIs**). Save the exact callback shown
   by Lodge; for production it is
   `https://lodgeplatform.com/api/connectors/oauth/quickbooks/callback`.
4. Paste the production Client ID and Client secret in Lodge’s shared setup
   wizard and save. Sandbox credentials cannot connect live companies.
5. Return to **Connect QuickBooks Online**, choose account access and allowed
   actions, then sign in, select a company and approve Intuit’s consent screen.

Do not enter the callback as a homepage, launch URL, or webhook. Lodge’s shared
app must satisfy Intuit’s production requirements before customers can connect.
A saved credential pair is not evidence of provider approval or successful login.

## Organization-owned apps

Open **Admin → Integrations → Connector sign-in**. The existing guided setup
shows the provider console, registration instructions, exact callback URLs,
required APIs, and scopes. Save the client ID and secret together. GitHub also
requires the app name from `github.com/apps/<app-name>` so customers can open its
repository installation screen directly.

This requires `tenant.integration.manage` in the selected tenant. Secrets are
encrypted and never returned by the API. Saving emits `tenant.oauth_client.updated`
without credential values. An incomplete tenant override blocks sign-in rather
than silently falling back to a different application.

| Status | Meaning |
| --- | --- |
| Ready: your organisation’s app | The tenant’s saved application is used. |
| Ready: Lodge’s shared app | The deployment application is used. |
| Partly saved | The tenant override is incomplete. Save both credentials. |
| Needs setup | No application credentials are available. |

Readiness describes configured credentials, not a successful live provider test.
Confirm the production callback and provider approval with a real sign-in.

## Provider registration

Every callback uses the deployment’s public origin followed by
`/api/connectors/oauth/<connector>/callback`. Copy the complete URLs shown in
Connector sign-in; providers compare them exactly.

| Provider | Connector callback names | Registration requirements |
| --- | --- | --- |
| Google | `gmail`, `google_drive`, `google_calendar`, `google_directory` | Web application; enable Gmail API, Drive API, Google Sheets API, Google Calendar API, and Admin SDK API. Allow Gmail readonly/send, Drive readonly, spreadsheets, Calendar events, and calendar list readonly scopes, and directory user readonly scope. Lodge requests Gmail send only when the user enables it. |
| Microsoft | `onedrive` | Web application supporting the common sign-in endpoint; delegated `offline_access`, `Files.Read`, `User.Read`. Save the client secret value. |
| Notion | `notion` | Public integration with Read content. The provider consent screen chooses pages. |
| DocuSign | `docusign` | eSignature integration key with Authorization Code Grant, a secret key, and the callback. Scopes `signature` and `extended`. Set `LODGE_DOCUSIGN_OAUTH_HOST` to `account-d.docusign.com` for developer accounts. |
| Intuit | `quickbooks` | QuickBooks Online accounting application, callback, and Production or Sandbox credentials (`environment: "production"` or `"sandbox"`). The user selects a company. |
| HubSpot | `hubspot` | CLI project app with private OAuth distribution and approved customer accounts, using the required scopes `oauth`, `crm.objects.contacts.read`/`.write`, `crm.objects.companies.read`/`.write`, `crm.objects.deals.read`/`.write`, and `crm.objects.owners.read`. The user selects a portal. |
| Salesloft | `salesloft` | Private team OAuth application created in the customer's own team under Your Applications > OAuth Applications > Create New (unless Lodge is partner-allowlisted). Use Authorization Code and scopes people:read, people:write, accounts:read, cadences:read, cadences:write, activities:read, emails:read, calls:read. |
| Airtable | `airtable` | OAuth integration with `schema.bases:read` and `data.records:write`, client secret, and callback. Lodge requests write access when an operator enables record changes. |
| GitHub | `github` | GitHub App with read-only Issues, Pull requests, and Metadata; expiring user tokens. Leave authorization during installation disabled: Lodge owns the state-checked authorization handshake. |

For HubSpot, run `hs project create`, choose App, private distribution, and OAuth.
Set `config.auth.redirectUrls` and `config.auth.requiredScopes` in
`app-hsmeta.json`, then run `hs project upload`. Copy credentials from
**Development > Projects > app > Auth** and add customer accounts under
**Distribution > Add approved account(s)**. Token exchange and refresh use
`https://api.hubspot.com/oauth/v3/token` with form-encoded body parameters.

For DocuSign, create each customer's private key in the developer account at
[Apps and Keys](https://admindemo.docusign.com/apps-and-keys). Choose
**User Application > Yes**, then **ADD SECRET KEY** and copy it before saving.
Add callback URIs with **ADD URI**. Use **Actions > Select Go-Live account**
for production review, then add a new secret and the redirect URIs in production.
Sharing a key across customers requires the DocuSign Partner Program.

For Google, manage scopes under **Google Auth platform > Data Access**,
publishing under **Audience**, and callback URIs under **Clients**. Copy the
client secret when it is created.

GitHub users sign in, open **Choose repositories on GitHub**, install or request
installation on their selected account/repositories, return to Lodge, and select
**Refresh accounts**. Organization policy may require a GitHub administrator to
approve the installation. Installation does not replace Lodge’s authenticated
account grant or allow another user to browse private credentials.

Intuit’s accounting consent is broader than individual record operations.
Lodge separately enforces the selected read/write actions before releasing the
connection for a request. Organization connector policy can disable writes or
unattended use regardless of provider consent.

## Deployment configuration

Use the settings `google_drive_client_id` / `google_drive_client_secret`,
`microsoft_client_id` / `microsoft_client_secret`,
`notion_client_id` / `notion_client_secret`,
`quickbooks_client_id` / `quickbooks_client_secret`,
`hubspot_client_id` / `hubspot_client_secret`,
`salesloft_client_id` / `salesloft_client_secret`,
`docusign_client_id` / `docusign_client_secret` with `docusign_oauth_host`,
`airtable_client_id` / `airtable_client_secret`, and
`github_client_id` / `github_client_secret` (environment prefix `LODGE_`).
GitHub additionally needs `LODGE_GITHUB_APP_SLUG`.

Tenant overrides use `oauth.google`, `oauth.microsoft`, `oauth.notion`,
`oauth.quickbooks`, `oauth.hubspot`, `oauth.salesloft`, `oauth.docusign`,
`oauth.airtable`, and `oauth.github` secret namespaces.
GitHub’s installation name is stored as `oauth.github.app_slug` alongside the
client pair. Connections remember the tenant application context used during
sign-in. Replacing an application registration requires reconnecting its
accounts; rotating a secret for the same application does not change its identity.

Browser errors provide a safe explanation and return link to Lodge. Provider
credentials and raw token-exchange responses are never shown to customers.
