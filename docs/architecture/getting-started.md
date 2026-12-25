# Getting started with Lodge

This walkthrough takes you from a freshly deployed Lodge instance
to "the research agent is answering questions from my documents" in
about 15 minutes. It assumes:

- You (or your operator) have already completed the [deployment
  guide](deploying.md) — the stack is up, the database is migrated,
  and you have a way to log in.
- You have at least one data source you want to ingest (a Google
  Drive folder, a OneDrive folder, or a read-only Postgres
  database).
- You have an API key for at least one LLM provider (OpenAI is the
  default — see [LLM providers](../llm-providers/) for alternatives).

If any of those is not true, start with [Deploying](../operations/deploying.md)
and come back.

Once Lodge is running and you can sign in, new users can follow the public
[Set up Lodge](../getting-started/set-up-lodge.md) guide. It walks through the
guided setup page: goal, AI, data, first app, and team.

## 1. Sign in

Navigate to your Lodge URL (for example, `https://lodge.your-company.com`).
You will land on the sign-in screen.

The form you see depends on how authentication is configured:

- **Local email + password** — Enter the credentials created by the
  seed script or by an existing admin. A fresh deploy from the seed
  script has `admin@lodge.local` with the random password the
  script printed. Change it after your first login.
- **Single sign-on** — Click "Sign in with SSO" and complete the
  OIDC flow with your identity provider.
- **Both** — Lodge exposes whichever methods are enabled. See
  [auth/](../auth/) for setup guides.

After successful sign-in you land in the workspace shell. Use
**New chat** for agent work, **Workspace** for project assets, and
the user menu to open the admin panel when your account has admin
access.

## 2. Open the admin panel

Click the **Admin** button in the top right, then choose **Admin
panel** from the dropdown. You arrive at the dashboard.

The left sidebar is the full admin surface. For getting started,
the ones you need in order are:

1. **Projects** — One or more already exist via the seed script;
   you can create more here.
2. **Providers** — Where you paste your LLM provider API keys.
3. **Models** — Where you pick which models the agent and embedder
   use.
4. **Pipelines** — Where you wire Lodge to your data, preview runs,
   trigger syncs, schedule recurring ingestion, and monitor progress.

## 3. Create a project (optional)

A project is Lodge's scope unit: every document, connector,
conversation, and data table belongs to exactly one project. The
seed script creates a default project, so you can use that and skip
this step — or create additional projects if you want to isolate
different teams or workstreams.

1. Click **Projects** in the sidebar.
2. Click **New project**.
3. Enter a name and description.
4. Click **Create**.

You can switch between projects at any time via the project picker
in the top banner.

## 4. Configure an LLM provider

The research agent needs a working LLM to answer questions, and the
ingestion pipeline needs an embedding model to make documents
searchable. Configure your chat provider here, and keep an OpenAI
embedding key configured for ingestion and semantic search.

1. Click **Providers** in the admin sidebar.
2. Find the provider you have an API key for (OpenAI, Google AI
   Studio, OpenRouter, MiniMax, Azure OpenAI, or Custom OpenAI-compatible).
3. Paste your API key into the **API key** field and click **Save**.
4. For non-default providers, also set the **API base** URL if it
   differs from the provider's default.

For detailed per-provider setup (where to get the key, which models
are worth enabling, cost considerations), see:

- [OpenAI setup](../llm-providers/openai.md)
- [Google AI Studio setup](../llm-providers/google-ai-studio.md)
- [OpenRouter setup](../llm-providers/openrouter.md)
- [MiniMax setup](../llm-providers/minimax.md)
- [Azure OpenAI setup](../llm-providers/azure-openai.md)
- [Custom OpenAI-compatible](../llm-providers/custom-openai-compat.md)

Once at least one provider has a key, go to **Models** and mark the
ones you want active — typically one chat model for the agent and
one embedding model for ingestion. The agent automatically uses the
most recently enabled chat model by default.

## 5. Add your first connector

Now wire Lodge to a data source.

1. Click **Pipelines** in the admin sidebar.
2. Use the connector controls on the Pipelines page and click **Add connector**.
3. Choose a connector type from the dropdown:

- For **Google Drive**, **Gmail**, or **OneDrive**, click the authorize button
  and complete the OAuth handshake in a new tab.
- For **Azure Blob Storage**, enter the account URL, container, and optional
  prefix. The deployment identity supplies credentials by default.
- For **Postgres**, fill in the host, database, username, tables
  allowlist, and password fields directly.

Full per-connector setup with credential creation (GCP projects,
Entra app registrations, least-privilege Postgres users) is in the
[`connectors/`](../connectors/) guides:

- [Google Drive](../connectors/google-drive.md)
- [OneDrive](../connectors/onedrive.md)
- [Azure Blob Storage](../connectors/azure-blob.md)
- [Postgres](../connectors/postgres.md)

After the connector is created it appears in the connector area of the
Pipelines page. The run controls are pipeline jobs; connector rows hold
credentials and source configuration.

## 6. Choose what to ingest

For file-based connectors (Drive, OneDrive), click **Sync entire
My Drive** (the folder selector button) to pick a specific folder
instead of the whole drive. You can also adjust which file
categories are ingested and how — click the collapsed row at the
bottom of the card to expand the per-category ingest modes:

- **documents**: `off` or `extract` (PDFs, Word, plain text, HTML). PDFs with
  embedded text use the fast text path; scanned PDFs fall back to bounded,
  page-level Tesseract OCR while preserving page citations. Azure Blob
  connectors can instead select **Codex Vision** under Document extraction for
  difficult scans; Lodge sends each complete rendered page to the configured
  vision-capable ChatGPT Codex model and preserves page-level evidence.
- **spreadsheets**: `off` or `tables` (CSVs and Excel become
  queryable Postgres tables)
- **images**: `off` or `register` (images are cataloged but not OCRed)
- **audio**: `off` or `register`
- **video**: `off` or `register`
- **other**: `off` or `register`

Every category is on by default (`extract`, `tables`, or `register`). Set a
category to `off` to leave those files out.

For Postgres connectors, the `tables` allowlist you set at creation
time is the scope — each table becomes a stream with its own cursor.

## 7. Preview and sync

Use the **Preview** action on the Pipelines page before committing
to a full ingestion. Lodge queues a non-destructive managed-pipeline
job that lists every file (or row count, for Postgres), breaks down
the estimated cost per LLM call, and shows the total wallclock time
estimate. If the numbers look right, confirm the run from the
preview result.

Use **Run sync** to queue the ingestion job immediately without a
preview. While it runs, the Pipelines page shows live progress for
each stream, including recent decisions such as skipped, ingested,
or failed.

## 8. Ask the agent a question

Once the first sync completes, use the admin shell navigation to
return to the workspace.

1. Select your project from the project picker.
2. Click **New chat** and type a question like "What does this
   project say about X?" — the agent searches your ingested
   documents and cites the sources it used.

The agent:

- Does **semantic search** over document chunks (using the
  embedding model you enabled).
- Does **structured query** over parsed spreadsheets / Postgres
  tables (via a SQL tool).
- Does **entity lookup** over the knowledge graph Lodge built
  during ingestion (people, organizations, places, concepts).

Every answer shows its sources — click them to open the underlying
document.

## Where to go next

- **Set up scheduled syncs** — Build a pipeline with a connector step
  for the connection and give it an interval or cron start. A connection
  never syncs on its own; the scheduler starts that pipeline's runs. See
  [Scheduled tasks](../admin-panel/scheduled-tasks.md).
- **Back up your deployment** — See the
  [Backups](../admin-panel/backups.md) walkthrough.
- **Enable SSO** — If you set up with local auth for the first run,
  switch to OIDC via one of the [auth](../auth/) guides.
- **Add more users** — See
  [Users and projects](../admin-panel/users-and-projects.md).
- **Day-2 operations** — [Operating](../operations/operating.md) covers upgrades,
  metrics, logs, and troubleshooting.

## Troubleshooting your first sync

**Nothing happens when I run a sync.**
Open **Pipelines** to see whether the managed-pipeline job is queued or failed.
Failures show a short error message; the most common causes are:

- **`auth_revoked`** — The OAuth token expired or was revoked. Click
  **Disconnect** from the connector action menu and re-authorize.
- **`folder_not_found`** — The configured folder was deleted or
  renamed in the source system. Open the folder picker and choose a
  new one.
- **`schema_mismatch`** — For Postgres, a table in the allowlist
  doesn't exist in the target database. Edit the connector and
  remove the missing table.

**The preview shows zero files.**
Check that:

- You picked the right folder (not an empty one).
- The per-category **ingest** modes are not all set to `off`.
- The service account / OAuth user actually has read access to the
  folder.

**The agent says "no documents match your query".**
The agent can only search documents that have completed ingestion.
Check **Pipelines** to confirm the sync finished and **Projects →
Documents** (or run a sync preview) to confirm the expected files
are present.

For deeper troubleshooting, see
[operating.md § Troubleshooting](../operations/operating.md#troubleshooting).
