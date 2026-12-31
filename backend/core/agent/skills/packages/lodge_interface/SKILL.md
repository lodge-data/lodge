<!-- Generated from backend/core/agent/platform_guide by scripts/check-platform-guide.py --generate. Do not edit. -->

## Lodge interface map

### Where things are

- **Left sidebar**: Left edge of every signed-in Lodge page; the toggle at its top collapses it to icons. New chat starts a conversation with the project agent. Below it is the project navigation (each item appears only for people with the capability it needs), then the person's chats with the project agent. Home appears here only outside a project. In an organization on the Free plan or the Growth trial, people who can change the plan see it at the bottom with Upgrade or Choose a plan, which opens the plan picker in place.
- **Top bar**: Across the top of every signed-in Lodge page. Left: the project switcher and, for members who can manage project versions, the Project version control, which shows Main or the branch being viewed and switches between them. Right: Apps (the grid icon, which opens the Apps page at /apps), Search (Cmd K on Mac, Ctrl K elsewhere), the notifications bell, and the account menu. People in multiple organizations can switch between them here. The menu also includes Account, where the person changes their login email, then Appearance, Take the tour, Contact support.
- **Chat beside workspace tabs**: /projects/{project_id}/research, the main working view of a project. The chat with the project agent sits beside a row of workspace tabs. Opening an app, table, document, map or other workspace opens it as a tab next to the chat, and the agent can see which tab is active. A phone shows one at a time: the chat button at the start of the tab row opens the chat over the workspace, and closing the chat or opening a page returns to it. With the agent capability, project navigation items open as page tabs here too. The new-tab picker can open separate Library and Data Map tabs, each keeping its own location while switching. Link parameters: conversation={id} reopens a chat, new=1 starts one, page={url-encoded project path} opens that page as a tab, and agent=closed opens the workspace with the chat collapsed. Reloading or reopening the project restores the chat's tabs and the tab that was last selected, with the chat closed until the person opens it; only new=1 opens on the chat. When a chat turn ends while an import, pipeline, record load or decision card it started is unfinished, the chat says what it is waiting for and carries on by itself when that finishes. A conversation link that no longer exists for the person resumes their latest chat instead. Library name and source-picker creates close their dialog on submission and continue in the bottom-right activity tray, including folder creates. The tray shows pending, created and failed items, can be minimized, and offers Open for saved workspaces. A late completion opens automatically only before further interaction or a page or request-identity change.
- **Fullscreen workspace**: A control at the right of the workspace tab bar. Hides the project navigation and chat so the workspace fills the window. Moving the pointer to the top edge reveals the tabs and an exit button; Escape or Exit fullscreen restores the layout.
- **Needs your OK**: A checklist button with a count badge in workspace toolbars such as Ontology Studio and automations; the full list is at /projects/{project_id}/approvals. Governed operations waiting for a person's approval. Apps that submit operations present their approval state in their own screens; Lodge opens this approval dialog for any run an app created without handling its approval.

### Project navigation (left sidebar, top to bottom)

- **Library** (/projects/{project_id}/workspace). Library: everything durable in the project (tables, files, documents, apps, transforms, networks and other workspaces) with folders and filters. The plus button creates or uploads assets.
- **App store** (/projects/{project_id}/store). App store: ready-made apps published as templates. Search them or filter by category, open a listing to see what it connects and what it adds, then Install matches it to the project's own types and opens the app for the agent to fit. Shown to people who can create apps. Needs app.write.
- **Data Map** (opens Ontology Studio). Data Map: opens Ontology Studio for the project, showing its object types, relationships and how sources map into them. People can enter data here by hand, with no file or connection: New item in Explore, Items adds one record through a form. To connect it to another record, they open the record and choose Link to record. Needs agent.use.
- **Connections** (/projects/{project_id}/connections). Connections: connect sources and accounts. People sign in to providers here and Lodge stores the credentials. Needs connector.read.
- **Branches** (/projects/{project_id}/branches). Branches: project versions. Create a branch, inspect its changes, merge it, or restore a deleted one. Needs branch.read.
- **Members** (/projects/{project_id}/members). Members: who is in the project and their role. Add member gives one person a role; the Group access section grants a whole group. Needs project.member.manage.
- **Apps & API access** (/projects/{project_id}/app-access). Apps & API access: register outside apps, their allowed origins and who can use them, and revoke them. Needs app.write.
- **Setup** (/projects/{project_id}/setup). Setup: the project's goal, its setup checklist and the questions waiting for the person (decision cards). Shows Finish setup or Review questions when something needs attention. Needs agent.use.

### Signed-in pages

- /change-password (Change password): Changes the signed-in person's password.
- /oauth/authorize (Connect an app): Consent screen where a person approves an outside app or agent connecting to Lodge as them.
- /connections/:connectorType/connect/:projectId? (Connect a provider): Starts signing in to a provider for a connection; reached from Connections or a connection link.
- /connections/:connectorType/disconnect/:projectId? (Disconnect a provider): Disconnects a provider account from a connection.
- /research (Chat (redirect)): Redirects to the active project's chat view.
- /artifacts (Assets (redirect)): Redirects to the active project's Library.
- /search (Search results): Full results for the top bar search.
- /settings/notifications (Notification settings): The signed-in person's notification preferences.
- /settings/email-sender (Email sender): The signed-in person's own email sending provider and credentials.
- /settings/account (Account): The signed-in person's login email. Changing it asks for their password, or a fresh Google or Microsoft sign-in, and takes effect when the new address opens the link sent to it. A pending change shows here and can be cancelled.
- /projects/:projectId (Project (redirect)): Reopens the project's chat view with the tabs it was left with, or the Library when there are none. Members without the agent workspace go to the Library.
- /projects/:projectId/home (Project home (redirect)): Redirects to the project Library.
- /projects/:projectId/research (Project chat and workspaces): The chat with the project agent beside workspace tabs. See the Chat beside workspace tabs region for link parameters.
- /projects/:projectId/workspace (Library): The project Library: every durable asset, with folders, filters and the plus button to create or upload.
- /projects/:projectId/welcome (Guided setup): Full-screen first run: connect an AI and say what to get done. The AI inside Lodge then builds in its ordinary chat with the app next to it; with an AI elsewhere, Lodge opens with a short tour and a corner pop-up says when it needs an answer or has something to open. Opens on a person's first visit; reopen it with Connect your AI in the profile menu, or Walk me through it in Setup.
- /projects/:projectId/setup (Setup): The project's goal, setup checklist and open decision cards.
- /projects/:projectId/store (App store): App templates the project can install, with search, a category filter, each template's listing and Install. Needs app.write.
- /projects/:projectId/start (Start from an app): Where a new self-serve organization's first login lands: the featured app templates to install, with links to the App store, the Library and the setup checklist.
- /projects/:projectId/data (Data (redirect)): Older Data links; opens the project's Ontology Studio.
- /projects/:projectId/transforms (Transforms): The project's SQL and Python transforms.
- /projects/:projectId/transforms/new-filter (New filter transform): Creates a transform from a filter.
- /projects/:projectId/transforms/graph (Transform dependencies): Graph of how transforms and their inputs and outputs depend on each other.
- /projects/:projectId/transforms/:workspaceId (Transform): One transform workspace.
- /projects/:projectId/transforms/:workspaceId/edit (Edit transform): Editor for one transform.
- /projects/:projectId/models (Models): The project's models.
- /projects/:projectId/models/:modelId (Model): One model's card, versions and runs.
- /projects/:projectId/members (Members): Project members and roles: Add member, and Group access to grant a group.
- /projects/:projectId/approvals (Approvals): Every governed operation waiting for approval in the project.
- /projects/:projectId/app-access (Apps & API access): Registered outside apps, their allowed origins and who can use them.
- /projects/:projectId/connections (Connections): The project's connections; ?type={connector_type} opens one provider.
- /projects/:projectId/branches (Branches): Project branches: create, inspect changes, merge and restore.
- /projects/:projectId/documents/:assetId (Document): A document's information page: profile, history and evidence.
- /projects/:projectId/documents/:assetId/open (Open document): Opens the document itself.
- /projects/:projectId/files/:assetId (File): A file's information page.
- /projects/:projectId/videos/:assetId (Video): A video's information page.
- /projects/:projectId/videos/:assetId/open (Open video): Opens the video player.
- /projects/:projectId/video-workspaces/:workspaceId (Video workspace): A video workspace.
- /projects/:projectId/document-workspaces/:workspaceId (Document workspace): A document workspace.
- /projects/:projectId/document-workspaces/:workspaceId/edit (Edit document workspace): Editor for a document workspace.
- /projects/:projectId/entities/:assetId (Record): One ontology record: properties, relationships, history and sources.
- /projects/:projectId/tables/:assetId (Table): A data table's information page.
- /projects/:projectId/tables/:assetId/pick (Pick from table): Opens a table in pick mode for choosing rows.
- /projects/:projectId/tables/:assetId/open (Open table): Opens the table itself.
- /projects/:projectId/network (Network): The project's network view of records and relationships.
- /projects/:projectId/network/workspaces/:workspaceId (Network workspace): A saved network workspace.
- /projects/:projectId/publications/:workspaceId (Published dataset): A published dataset workspace.
- /projects/:projectId/publications/:publicationId/standalone (Published dataset (standalone)): A published dataset without the project shell.
- /projects/:projectId/spreadsheet/:workspaceId (Spreadsheet): A spreadsheet workspace.
- /projects/:projectId/operations-workspaces/:workspaceId (Operations (redirect)): Older Operations links; opens the same workspace in Ontology Studio.
- /projects/:projectId/ontology-studio/:workspaceId (Ontology Studio): Ontology Studio: object types, relationships, operations and source mappings. Explore, Items lists the records; New item there adds one by hand, and Link to record on a record's own page connects it to another.
- /projects/:projectId/apps/:workspaceId (App): An app inside Lodge, opened as a workspace beside the project chat.
- /projects/:projectId/apps/:workspaceId/data (App data): For project admins: every record and link type an app reads, in its project and approved source projects, with the tables, connections and sheets they come from, last refresh and open alerts.
- /projects/:projectId/apps/:workspaceId/run (Run app): Opens only the app for a member with app.read, below a thin Apps bar that leads back to the Apps page, with no chat or navigation. ?branch={id} opens a test version.
- /projects/:projectId/apps/:workspaceId/view-as (Open app as someone): Starts a read-only View as session and opens the app in it, for people who may view as others. ?as={name, user:id or guest:id} names the person and ?branch={id} opens a test version. A guest opens the published app, which has no test version.
- /projects/:projectId/automations/:workspaceId (Automation): An automation workspace.
- /projects/:projectId/workspaces/:type/:workspaceId/standalone (Workspace (standalone)): Older standalone workspace links.

### Pages that work without a project session

- /login (Sign in): Lodge sign-in page.
- /setup (Initial setup): First-run administrator setup page for an uninitialized instance. Locks permanently once the first user account exists.
- /set-password (Set password): Sets a password from an invitation or reset link.
- /confirm-email (Confirm new login email): Opens from the link emailed to a new login email address. Confirms the change and signs the account out everywhere, or says why it could not: the link expired, was already used, was cancelled, or the address belongs to another account.
- /status (Status): Service status page.
- /marketplace/microsoft (Microsoft Marketplace sign-up): Where a Microsoft Marketplace purchase lands: the buyer signs in with Microsoft and Lodge creates their organization on the plan bought, billed through Azure. It works only once the Marketplace offer is set up.
- /embed/:token (Embedded publication): A publication embedded on another site through an embed token.
- /share/:token (Shared dataset): Read-only, citable landing page for a published dataset opened from a share link; no sign-in.
- /a/:token (Published app): A published app opened from its public or signed-in link. Shows only the app, with no Lodge chat or navigation.
- /apps (Apps): Every app the person can open, across the organization, each with its thumbnail: for a member the apps their own access admits, for a guest the apps they were given. Outside the Lodge shell. Signed out it asks the person to sign in; ?org={slug}, or the organization's custom domain, shows that organization's guest sign-in. Members who use only apps land here after sign-in.

### Other

- /foundry/corpus (Corpus foundry): Internal control-plane page for Lodge's own operators; system administrators only and only where the internal control plane is enabled.
- /foundry/managed-deployments (Managed deployments): Internal control-plane page for Lodge's own operators; system administrators only and only where the internal control plane is enabled.
- * (Not found): Any unknown address.

### Administration pages

- Admin > **Dashboard** (/admin): Admin overview. Who: access.authority.manage or access.check or access.benchmarks.approve or access.rules.read or access.rules.write or marking.authority.manage or marking.vocabulary.read or marking.vocabulary.write or security.audit.manage or security.audit.read or tenant.administer or tenant.asset.manage or tenant.communication.manage or tenant.credential.manage or tenant.governance.manage or tenant.integration.manage or tenant.model_compute.manage or tenant.ontology.manage or tenant.pipeline.manage or tenant.realtime.manage or tenant.retention.manage or tenant.settings.read or tenant.settings.write or tenant.user.manage or tenant.user.read.
- System > **Integrations** (/admin/integrations): Tenant-scoped credentials for third-party services. Who: tenant.settings.read or tenant.communication.manage or tenant.integration.manage.
- System > **System Health** (/admin/system): Live dependency checks, uptime, runtime counters. Who: system administrators only.
- System > **Realtime** (/admin/realtime): Realtime collaboration health + active connections by project. Who: system administrators only.
- System > **Backups** (/admin/backups): Database snapshots and restore guidance. Who: system administrators only.
- System > **Disaster recovery** (/admin/dr): PITR readiness, WAL-G base-backup history, and restore-drill outcomes. Who: system administrators only.
- System > **Asset restore** (/admin/asset-restore): Browse archived assets across kinds and restore them with one click. Who: tenant.asset.manage.
- System > **Branding** (/admin/branding): Organization name, logo, and colors on the login page and app. Who: tenant.settings.read.
- System > **Custom domains** (/admin/custom-domains): Hostnames that resolve to this organization. Who: tenant.settings.read.
- System > **Config** (/admin/config): Runtime configuration and feature flags. Who: system administrators only.
- Data > **Projects** (/admin/projects): Create, edit, and manage projects across the team. Who: tenant.settings.read.
- Data > **Asset Health** (/admin/asset-health): Cross-project lineage exceptions and health task actions. Who: tenant.asset.manage.
- Data > **Lineage Edge Types** (/admin/edge-types): Typed vocabulary for asset lineage edges. Who: tenant.ontology.manage.
- Data > **Storage** (/admin/storage): Per-project storage footprint. Who: tenant.asset.manage.
- Data > **Quality Rules** (/admin/quality-rules): Define and run data quality rules. Who: tenant.ontology.manage.
- Data > **Tenant Config** (/admin/tenant-config): Per-tenant model, budget, extraction, and BYO keys. Who: tenant.settings.read.
- Data > **Glossary** (/admin/glossary): Shared terminology across the catalog. Who: tenant.asset.manage.
- Data > **Custom Fields** (/admin/asset-custom-fields): Define schema extensions on assets. Who: tenant.asset.manage.
- Operations > **Asset Graph Runtime** (/admin/assets): Compute-asset registry, backfills, stale nodes, and retry queue. Who: tenant.asset.manage.
- Operations > **Scheduled Tasks** (/admin/scheduled-tasks): Cron jobs and their last-run state. Who: system administrators only.
- Operations > **SLO Overview** (/admin/slo): Service-level objective tracking and burn rates. Who: system administrators only.
- Operations > **Observability** (/admin/observability): Traces, metrics, and external observability links. Who: system administrators only.
- Operations > **Search** (/admin/search): Search index and reindex controls. Who: tenant.asset.manage.
- Operations > **Alert Channels** (/admin/alert-channels): Outbound webhook destinations for operational alerts. Who: tenant.communication.manage.
- Access > **Users** (/admin/users): Manage accounts, admin privileges, and access. Who: tenant.user.read.
- Access > **Guests** (/admin/guests): Outside people, linked records, and guardian consent. Who: tenant.user.read.
- Access > **Invitations** (/admin/invitations): Pre-approve people to sign in to this organization. Who: tenant.user.manage. Requires the sso plan.
- Access > **Signup requests** (/admin/free-requests): Accept verified signups as managed organizations without a card. Who: system administrators only.
- Access > **Groups** (/admin/groups): Org-wide groups; project admins grant them roles. Who: tenant.user.read.
- Access > **Access Control** (/admin/access-control): Roles, access rules, clearances, and access checks. Who: tenant.user.read or access.rules.read or access.check or marking.vocabulary.read or marking.vocabulary.write or marking.authority.manage.
- Access > **Single sign-on** (/admin/tenant-sso): Connect this organization to its own identity provider. Who: tenant.settings.read. Requires the sso plan.
- Access > **SCIM provisioning** (/admin/scim-mappings): Map identity-provider groups to Lodge access, with drift report. Who: tenant.settings.read. Requires the scim plan.
- Access > **Clearances** (/admin/clearances): Clear people for, and classify data with, the markings you operate. Who: people with authority over a marking.
- Access > **API Keys** (/admin/api-keys): Programmatic access tokens for integrations. Who: tenant.credential.manage.
- Access > **Embeds** (/admin/embeds): Read-only iframe embed tokens for publications. Who: tenant.integration.manage.
- Access > **Webhooks** (/admin/webhooks): Outbound event subscriptions. Who: tenant.integration.manage.
- Access > **AI** (/admin/ai): Connect this organization's own chat and search models. Who: tenant.settings.read.
- Access > **Providers** (/admin/providers): Configured LLM and embedding providers. Who: system administrators only.
- Access > **Models** (/admin/models): Per-task model selection and overrides. Who: system administrators only.
- Compliance > **Audit Log** (/admin/audit): Hash-chained record of all admin actions. Who: security.audit.read. Requires the audit_log plan.
- Compliance > **Audit Destinations** (/admin/audit-destinations): Forward audit events to external SIEMs. Who: security.audit.read. Requires the audit_destinations plan.
- Compliance > **Evidence** (/admin/evidence): SOC 2 / HIPAA aggregated controls snapshot. Who: system administrators only. Requires the enterprise_admin plan.
- Compliance > **SOC 2 Controls** (/admin/compliance-controls): Per-control implementation status with evidence pointers. Who: system administrators only. Requires the enterprise_admin plan.
- Compliance > **Security Review** (/admin/security-review): Active service accounts, API keys, webhooks, share links, embed tokens, audit destinations. Who: tenant.governance.manage. Requires the compliance plan.
- Compliance > **Compliance Flags** (/admin/compliance-flags): FERPA + ITAR/EAR per-project classification. Who: tenant.governance.manage and tenant.settings.read. Requires the compliance plan.
- Compliance > **Retention Policies** (/admin/retention-policies): Per-asset-kind archive-after schedules. Who: tenant.retention.manage.
- Compliance > **Broadcast** (/admin/broadcast): Banner notice for signed-in users. Who: tenant.communication.manage.
- Enterprise > **Tenants** (/admin/tenants): Provision tenants and manage their branding, domains, settings, and lifecycle. Who: system administrators only. Requires the enterprise_admin plan.
- Enterprise > **Authentication** (/admin/authentication): SSO, invitations, SCIM provisioning, and sign-in policy. Who: system administrators only. Requires the enterprise_admin plan.
- Enterprise > **Billing & Usage** (/admin/billing-usage): Tenant usage, limits, billing export, and project attribution. Who: tenant.settings.read. Requires the enterprise_admin plan.
- Cost > **Model Usage** (/admin/usage): LLM, embedding, token, and per-user spend. Who: tenant.model_compute.manage.
- Cost > **Model Compute** (/admin/model-compute): GPU runners and compute profiles for model runs. Who: tenant.model_compute.manage.

Admin pages reached from links inside other admin pages:

- /admin/users/:userId/notifications: tenant.user.read and tenant.communication.manage
- /admin/ontology-studio: tenant.settings.read
- /admin/ontology-vocabulary: tenant.settings.read
- /admin/ontology-curation: tenant.settings.read
- /admin/ontology-completeness: tenant.settings.read
- /admin/entity-types: tenant.settings.read
- /admin/relationship-types: tenant.settings.read
- /admin/entity-resolution: tenant.settings.read
- /admin/entity-graph-revisions: tenant.settings.read
- /admin/ontology-fact-review: tenant.settings.read
- /admin/ontology-snapshots: tenant.settings.read
- /admin/ontology-owl: tenant.settings.read
- /admin/ontology-migration: tenant.settings.read
- /admin/billing-reports: tenant.settings.read
- /admin/cost-attribution: tenant.settings.read
- /admin/tenant-summary: tenant.settings.read
- /admin/tenant-usage: tenant.settings.read
- /admin/tenant-quotas: tenant.settings.read
