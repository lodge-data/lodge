# Operating Lodge

Day-2 operations guide: migrations, upgrades, backups, logs, troubleshooting. For initial deployment see [deploying.md](deploying.md).

The `docker compose` commands here work with either Compose file. If you run the
core stack, select its file once per shell:

```bash
export COMPOSE_FILE=docker-compose.core.yml
```

Sections that mention nginx, the realtime sidecar, OpenSearch, the app editor or
separate worker pools apply only to the full Compose file.

For proxy network separation and host malware coverage, see
[host security controls](host-security-controls.md).

## Scheduled tasks

Lodge runs a separate `scheduler` container that handles four jobs on every 60-second tick:

1. **Connector retry recovery** — re-dispatches transient connector attempts whose delayed broker message missed its pickup window, while invalidating late duplicate messages.
2. **Periodic task registry** — iterates cron-scheduled tasks and runs any that are due. The managed-pipeline dispatch task claims due pipeline triggers and offers stored webhook events to the pipelines that listen for them; connections have no schedule of their own.
3. **Managed-pipeline recovery** — requeues active pipeline runs whose worker heartbeat is stale.
4. **Waiting chats** — starts the next turn of each chat whose background work has finished, through the same research stream path as a typed message.

A resumed chat keeps its conversation, project, tenant, project branch, owner,
model choice, quota checks and Stop control. A missing model is retried with
backoff; an inactive owner stops it.

The periodic task registry currently contains:

| Task | Default schedule (UTC) | What it does |
|---|---|---|
| `backup_daily` | `0 3 * * 0` (03:00 UTC Sunday) | Runs `pg_dump` into the configured Lodge snapshot store: local, S3-compatible, or Azure Blob. Weekly because each dump reads the whole database; the managed server's point-in-time restore covers the days between. Connects as `LODGE_BACKUP_DATABASE_URL` when set (see below). Separate from provider backups. |
| `backup_verify_daily` | `0 5 * * *` (05:00 UTC) | Probes recent Lodge snapshot files with `pg_restore --list`; it does not exercise a full database restore. |
| `retention_purge_daily` | `0 4 * * *` (04:00 UTC) | Hard-deletes soft-deleted documents whose `deleted_at` is older than `LODGE_RETENTION_DAYS`. |
| `dr_alerts_dispatch` | every 15 min | Walks DR alert rules and dispatches stale-backup / archiver-failure / replication / drill-failure alerts. |
| `synthetic_probes_dispatch` | every 5 min | Runs every registered synthetic probe (DB connectivity, object storage health, realtime reachability). |
| `audit_chain_verify` | hourly | Walks the audit log and verifies every row's hash chain; surfaces tamper / truncation findings. |
| `tenant_exports_dispatch` | every 15 min | Walks per-tenant export schedules, dispatches due exports, and applies each tenant's export retention window. |
| `llm_models_sync_daily` | `0 5 * * *` (daily 05:00 UTC) | Lists every provider Lodge holds platform credentials for, merges public pricing catalogs, adds new models, and disables (never deletes) models a provider no longer offers unless a workload is pinned to them. Runs on a worker. In air-gapped deployments, set `LODGE_SCHEDULED_LLM_REFRESH_ENABLED=false`. |
| `health_compute_6h` | every 6 hours | Computes per-asset health metrics (size, edge counts, lineage status) across every project. |
| `quality_eval_3h` | every 3 hours | Iterates enabled `data_quality_rules` and persists run outcomes. |
| `transform_dispatch_5m` | every 5 min | Dispatches transforms whose `schedule_cron` is due or whose declared inputs materialized after their last run. A transform whose last editor can no longer edit it has its schedule turned off instead, recorded in the audit log as `transform.schedule.stopped`; anyone who can edit it can turn the schedule on again. |
| `managed_pipeline_dispatch_1m` | every 1 min | Queues pending and running managed-pipeline advances and creates due interval/cron runs; offers reach workers after the scheduling transaction commits. |
| `managed_pipeline_writebacks_1m` | every 1 min | Dispatches approved managed-pipeline outbound writebacks with durable retry posture. |
| `agent_goal_waits_1m` | every 1 min | Wakes waiting chats and pipeline agent tasks when their decision, import, pipeline, mapping, or resolution work reaches a finished or action-required state, when a matching terminal event arrives, or when its wait deadline passes. |
| `operational_rules_2m` | every 2 min | Wakes operational rules: events since the durable watermark, objects dwelling past a threshold, schedules whose bucket is due. |
| `engineering_verification_refresh_5m` | every 5 min | Rechecks bounded due engineering-verification packages in Main and every active branch, persists their current invalidation basis, and emits one review event per changed stale fingerprint. |
| `reply_correlation_5m` | every 5 min | Joins inbound Gmail threads back to the operational objects whose send started them, so `awaiting_reply` can advance. |
| `notifications_dispatch_2m` | every 2 min | Sweeps recent `domain_events` and materializes notification rows for matching subscriptions. |
| `email_digest_1h` | hourly | Emits per-user digest emails when each user's cadence interval (daily or weekly) has elapsed. |
| `search_index_2m` | every 2 min | Sweeps recent `domain_events` and upserts OpenSearch docs for every distinct asset touched. |
| `workspace_index_2m` | every 2 min | Sweeps document workspace events and re-embeds changed workspace contents into pgvector. |
| `pending_embedding_2m` | every 2 min | Queues search indexing for documents uploaded while their organization had no search model, once it has one. A document whose indexing run failed is left for the pending-embedding backfill (`POST /api/admin/assets/documents/pending-embedding/backfill`); that backfill also re-queues documents marked `skipped_permanent` with `no_chunks` whose original is still stored. |
| `effective_membership_certification_10m` | every 10 min | Queues a worker job that persists the effective membership set of each active graph revision missing one, so entity reads stop rebuilding it per request. Reads of such a revision also queue the job once. |
| `slack_dispatch_2m` | every 2 min | Sends pending `delivery=slack` notifications as direct messages from each project's Slack connection. |
| `self_serve_recovery_1m` | every 1 min | Grants the included monthly AI credit to new Free and Growth trial organizations whose grant was refused at signup, up to 50 at a time. System administrators receive a notification when a grant keeps failing. |
| `self_serve_welcome_email_1m` | every 1 min | Emails each new self-serve organization's administrator a welcome with the link to their workspace (and, on a Growth trial, that the trial is on). Retries until the email provider accepts it. |
| `organization_data_export_ready_email_1m` | every 1 min | Emails the administrator who requested an organization data export once it is ready, with a link to the export section of Billing & Usage. Retries until the email provider accepts it. When the organization has no email sender or public address configured, the export page says no email was sent. |
| `organization_data_export_expiry_15m` | every 15 min | Deletes organization data export archives whose seven-day download window has closed, and any upload left behind by an export that failed or was cancelled. |
| `self_serve_starting_use_case_1m` | every 1 min | Copies the starting use case chosen at signup (its definition, the data a person put into it and frozen copies of the tables its connectors filled, but not what its pipelines produce or the connectors themselves) into the new organization and runs its pipelines that need no AI once. Their schedules start paused. |
| `self_serve_use_case_ai_runs_5m` | every 5 min | Runs a copied use case's AI pipelines once, after the organization connects both its chat and embedding models on the AI settings page. |
| `organization_purge_1m` | every 1 min | Finishes deleting each organization its own administrator deleted from Billing & Usage: removes its stored files, Iceberg and per-table PostgreSQL tables, then every row it owns. Up to 20 organizations a run; one that fails is logged and retried on the next run. The audit log and Growth trial records are kept. |
| `growth_trial_expiry_daily` | daily 00:25 | Moves every 14-day Growth trial that ended without an upgrade to the Free plan. Its data stays. Projects and people past Free's limits stay too, but adding new ones is refused until the organization upgrades. |
| `webhook_dispatch_2m` | every 2 min | Sweeps recent `domain_events`, matches webhook subscriptions, POSTs HMAC-signed payloads. |
| `text_mention_linking_5m` | every 5 min | Links source entities to the target entities their text names, for every enabled `text_mention` relationship type (one bounded, idempotent pass per project). |
| `spatial_proximity_linking_5m` | every 5 min | Links source entities to the target entities within the type's radius, for every enabled `spatial_proximity` relationship type (one bounded, idempotent pass per project; needs PostGIS). |
| `brief_scoring_1h` | hourly (:20) | Appends each briefed entity's named-parts score as a `brief_score` observation, one per entity per hour bucket, for every type whose summary card declares a brief. |
| `materialization_freshness_15m` | every 15 min | Queues a durable materialization run for eligible active tabular mappings whose DataTable has a transaction newer than its last run, per project, in dependency order, a bounded slice per tick; model prediction mappings require an explicit run and are excluded; compatible schema drift is re-pinned first; a mapping whose last run failed on the same source waits 15 min, then 30, 60 … up to a day before it is retried; a mapping an operator paused (`POST /api/ontology/tabular/mappings/{id}/pause`) is skipped until it is resumed. |
| `storage_metering_30m` | every 6 hours | Samples object-storage usage and writes a `storage_bytes` gauge event. |
| `database_metering_30m` | every 30 min | Samples PostgreSQL physical usage and writes deployment and tenant-attributed `database_bytes` gauges. |
| `active_users_metering_1h` | hourly | Counts distinct active users per tenant; writes one `active_users` gauge event per tenant. |
| `azure_worker_slot_recovery_1m` | every 1 min | Checks one Azure worker execution and releases up to 32 of its slots only when Azure reports that exact execution has stopped. Unmeasured usage remains reserved. |
| `vm_worker_slot_recovery_1m` | every 1 min | Checks one supervised VM worker and releases up to 32 of its slots only after its process tree releases the ownership lock. Unmeasured usage remains reserved. |
| `retention_policies_6h` | every 6 hours | Applies enabled `RetentionPolicy` rules: archives rows of the declared `asset_kind` past `archive_after_days`. |
| `saved_search_alerts_5m` | every 5 min | Replays each alert-enabled saved search; fires in-app notifications + DomainEvents on new matches. |
| `asset_graph_sensors_2m` | every 2 min | Bridges `DomainEvent` stream to asset-graph runtime; matches verbs against registered `@sensors` and dispatches triggered assets. Runs on the `maintenance` worker queue with a one-hour limit, because a triggered projection rebuild can take half an hour. |

The run-lifecycle sweep is not in this table. The scheduler process runs it
every ten seconds on its own thread and database connection
(`backend/workers/run_dispatch_loop.py`), so a slow periodic task or a deploy
waiting on a task's drain lease cannot stop dispatch. It applies the shared
bounded recovery contract to ontology materializations, mapping purges,
project-branch runs, and worker-backed ontology operations: it marks stalled
work, re-dispatches expired or lost work fairly across eligible branch scopes,
and terminalizes deadlines or exhausted attempts.
`LodgeRunDispatchStalled` fires when no pass has completed for five minutes.

The scheduler also runs the access hold loop on its own thread and connection.
Every five seconds it reads the record holds, exports how many records are held
and how long the oldest has been hidden, and sends a held-record drain when a
held record's check is queued (`docs/auth/data-access.md`).
`LodgeAccessHoldsStale` pages when a record has been hidden for more than five
minutes, and `LodgeAccessHoldLoopStalled` warns when the loop stops completing
passes.

Managed-pipeline scheduling and connector callbacks only persist control state
and offer work after commit. The advance worker resolves the run's current
person, closes its control connection, and executes through one governed runtime
connection. Output writes and their snapshot checks share that transaction;
snapshot rejection rolls back the node's active savepoint. A disconnected transaction
ends the advance instead of attempting subsequent nodes on the broken connection.
Pending and running runs remain eligible for the next scheduling tick if a broker
offer fails.

Deadlock and serialization failures end the advance before node failure writes.
The worker rolls back uncommitted work and offers a delayed retry with the run's
persisted authority. An aborted PostgreSQL transaction is not usable merely
because SQLAlchemy still reports an active session; failure recording waits for
a fresh transaction. Live-window lock timeouts retain their node-level deferral.

A task's slot is claimed when it **starts**, not when it finishes: `next_run_at`
advances to the next occurrence before the handler is invoked. A task killed
mid-run therefore waits for its next cron slot rather than re-firing as soon as
a worker comes back. That matters for anything long enough to span a deploy —
the nightly `pg_dump` takes over twenty minutes, and a container converge
during it used to start a second full dump minutes later. The visible cost is
that an interrupted occurrence is skipped rather than retried, which for a
scheduled job is the safer trade: a missed run is bounded and shows up as a
stale `last_run_at`, a re-run loop is neither.

`backup_daily` does not run inside the scheduler. The scheduler runs every
other task, connector dispatch, and pipeline nudge serially in one tick, and a
dump of tens of GB held that tick for over an hour. So the tick only claims the
slot (status `queued`, `next_run_at` advanced) and enqueues the run on the
`maintenance` queue, and a worker runs the dump. The worker message carries the
claim, so a message redelivered after its worker died (a deploy restart
mid-dump) finds the row already `running` and does nothing. A `queued` or
`running` row that records no outcome within the task's running window is
closed as `failure` and alerted. An admin "run now" takes the same claim and
is refused with 409 while a run is queued or running. The run's drain lease names the worker
container, so a deploy holds the worker back during the dump. Check a run with
`docker logs lodge-worker | grep backup_daily`; the scheduler logs only
`-> queued on worker`.

`access_governance_1m` only asks the existing maintenance actor to drain persisted
access work. Its scheduled success means that request reached the broker; rule
and record jobs keep their own durable status, progress, and cancellation in
Admin → Data access. A broker failure records a failed scheduled attempt and is
retried on the next scheduled occurrence. Pending records remain unreadable
until the worker classifies them; the scheduler never drains them inline.
When a writer locks one record, the worker splits the blocked batch and
classifies unlocked groups independently. Locked records retain their access
holds and retry after the write finishes, without consuming the failure budget.

Managed pipelines wait when classification temporarily hides their input or
output tables. Finished steps keep their source receipts and resume publication
after access updates finish; they do not rerun the transform or report the table
as deleted. These waits remain cancellable. Missing or unauthorized sources
still fail when no access refresh is pending.

Mapping input approvals scan the named mapping and source revision. Their
progress counts matching records, including archived records and branch copies;
bundled relationship totals estimate matching slots. Full record values and the
normal authority, revision, lease, and cancellation checks remain in force.

Each task writes a `*.scheduled` event to the audit log, so you can query the full history from `/admin/audit` with `event_type` filter `backup.scheduled`, `retention.purge.scheduled`, or `llm_models.sync` (the catalog sync's change report).

> **First boot:** the api container also runs a one-shot model catalog refresh immediately after seeding the model registry, so the Admin → Models page shows the full current catalog without waiting for the first weekly tick. The refresh runs in a daemon thread and never blocks startup; if GitHub is unreachable the curated seed list stays in place.

### Tuning schedules

Cron expressions are configurable via env vars:

```bash
# Kill the whole registry (connector sync keeps running)
LODGE_SCHEDULED_TASKS_ENABLED=false

# Disable one specific task
LODGE_SCHEDULED_BACKUP_ENABLED=false

# Override the schedule (5-field cron, UTC)
LODGE_SCHEDULED_BACKUP_CRON="*/30 * * * *"   # every 30 minutes
LODGE_SCHEDULED_RETENTION_CRON="0 5 * * 0"   # Sundays at 05:00 UTC
LODGE_SCHEDULED_ENGINEERING_VERIFICATION_REFRESH_CRON="*/10 * * * *"
```

Engineering verification refresh can also be disabled with
`LODGE_SCHEDULED_ENGINEERING_VERIFICATION_REFRESH_ENABLED=false`. Its default
recheck interval is 900 seconds and its bounded page is 100 runs per branch
scope; operators can tune these with
`LODGE_SCHEDULED_ENGINEERING_VERIFICATION_REFRESH_INTERVAL_SECONDS` and
`LODGE_SCHEDULED_ENGINEERING_VERIFICATION_REFRESH_MAX_RUNS_PER_SCOPE`.

Invalid cron expressions fall back to the built-in defaults with a warning in the scheduler log; a typo will never silently disable a task.

### Admin panel view

The `/admin/scheduled-tasks` page shows all registered tasks with their cron, last run time, last status, last error (if any), last duration, progress, cancellation state, and next scheduled run. Each row has a **Run now** button that queues the task on the scheduled-task worker and returns after the run is accepted. Long-running jobs should update `scheduled_task_state.progress_*` and check `cancel_requested_at` between phases so operators can watch and cancel them from the admin page.

### When scheduled tasks fail

Task failures never take the scheduler process down. The scheduler:

1. Catches the exception, logs it at `ERROR` level with the full traceback
2. Writes `last_status = "failure"` and the failure message to `scheduled_task_state`
3. Writes a `*.scheduled` audit event with `outcome = "failure"` and the error in `details.error`
4. Computes `next_run_at` per the task's cron and moves on

Operators should watch for failed tasks via:

- The `/admin/scheduled-tasks` UI page (colors failed rows red)
- The audit log (`/admin/audit?outcome=failure`)
- Sentry (if `LODGE_SENTRY_DSN` is set, the `logger.exception` call surfaces the error)

### Adding a new scheduled task

1. Write a handler in `backend/core/ops/tasks/my_task.py` that takes a `Session` and returns `None`. Raise an exception on failure — the scheduler will record it.
2. Add a new `PeriodicTask` entry in `backend/core/ops/scheduled_tasks/registry.py::_build_registry`.
3. Optionally add a cron env var to `backend/config.py` if the schedule should be operator-tunable.
4. Write a unit test that exercises the handler with a mocked session.

## Running the stack

The `Makefile` wraps the common commands. From the repo root:

```bash
make up       # start production stack (docker compose up -d)
make down     # stop the stack, preserve volumes
make logs     # tail logs from all services
make shell    # open a bash shell inside the api container
make db-shell # open a psql shell inside the db container
```

For host-native development, use `make dev-local`. The API, worker, and
scheduler run from an immutable environment under
`$LODGE_LOCAL_STATE_DIR/backend-runtime`. Lodge installs the locked backend
dependencies there with copied package files, so a long-running worker does
not depend on disposable `uv` cache archives. A requirements or lockfile
change selects a new hash-addressed environment on the next start. Stop the
local services before manually removing older `venv-*` directories.

Local worktrees may share one Redis server, but `dev-local-env.sh` assigns each
worktree a distinct Dramatiq namespace so its workers consume only its jobs.
Start the API, worker, and scheduler through the same local environment. Set
`LODGE_WORKER_BROKER_NAMESPACE` explicitly only when those processes are meant
to share a queue across worktrees.

## Database migrations

Migrations are Alembic and run automatically when the `api` container starts. You should only need to run them manually when:

- You want to apply migrations without restarting the API (rare)
- You're creating a new migration during development

```bash
# Apply any pending migrations manually
make migrate

# Create a new migration (development)
make migration msg="add my table"
```

Migrations are idempotent — re-running them is safe.

### Studio compatibility preparation

Revision `0754a` prepares inference receipt/schema custody and the project
Data Map reference and personal-view storage. It preserves existing
workspace rows and does not activate the newer model-serving runtime.

Deploy this preparation and the compatible asset readers to APIs and workers
before deploying a version that emits project Studio references. Existing
applications continue using their current workspace behavior during this stage.
Do not remove retained Studio history or personal preferences during an
application rollback. The migration checks retained definitions and stops when
they differ from the reviewed schema.

## Upgrading between versions

There are no tagged releases yet; v0.1.0 is planned. Until then, `main` is the
version to run. Read the commits since your last upgrade, then:

```bash
# 1. Take a backup and copy it off the host (see "Backup and restore")
docker compose exec -T api python -c \
  "from backend.core.ops import backup; print(backup.create_backup().filename)"

# 2. Get the new code
git pull

# 3a. Published images
docker compose pull --policy always
docker compose up -d

# 3b. Or build from source
docker compose up -d --build

# 4. Verify
docker compose ps
curl -fsS http://127.0.0.1:8000/healthz/ready
```

The core stack runs migrations in the one-shot `migrate` service before the API
starts. If a migration fails, the API does not start: read
`docker compose logs migrate`, then restore the backup and the previous code if
you cannot fix it.

## Production smoke checks

Project navigation opens Library directly in the project surface
without creating or opening a chat. In a research tabset, use the new-tab
workspace picker and choose Open Library or Open the Data Map. Each choice opens
a separate tab, so different folders and Data Map sections can remain open side
by side. Library, asset profiles, and workspaces open as peer tabs in that
existing tabset; Library can start a tabset without a workspace.
Within research, opening an asset or workspace from Library or a profile keeps
the same shared chat, which starts collapsed. Switching tabs preserves each
Library tab’s folder and filters, each Data Map tab’s current view, and mounted
editor state. Asset page tabs are stored for the current browser
session, scoped to the user, project, branch, and conversation. Existing
standalone and editor links redirect to workspace tabs. Global home and settings
remain normal navigation.

The project sidebar opens **Library**, **Data Map**, **Connections**,
**Branches**, **Members**, and **Apps & API access** in the existing tab strip.
**Setup** appears with a **Finish setup** badge while work remains.
Transforms are assets in Library; approvals remain available where work requires
review. Existing Home links open Library.

Project entry resumes the latest accessible conversation and opens Library
alongside it. **New chat** explicitly starts a fresh conversation. Opening assets
keeps the current conversation and its other tabs.

**Data Map** browses the project's items by kind, with search, selection,
pagination, and a details inspector. Each project has one Studio, opened from
the project sidebar; it is not a Library or My files asset. Personal view settings
stay private, while Data Map edits follow the active project branch:
**Explore → Items** uses the same item browser, and **Explore → Work items**
retains operational objects, lifecycle boards, and tables. Opening an item
adds its info page to the existing workspace tabs. **Design** defines kinds and
links; **Operate** contains actions and automations. Automations run an
action when an object changes state, a property changes, or a schedule is due.
Ingestion and transformation pipelines remain Library assets.
**See blueprint** opens the selected kind in Blueprint.
For a saved kind, its **Picture** setting can use a text or URL detail containing
image URLs. Select **None** to remove that binding. Uploaded pictures take
precedence over the URL detail.

Each **Shared files** and **My files** collection has an **Apps** entry.
It includes apps in nested folders within that collection and preserves the
normal read and sharing rules. Search, sorting, and creation stay in the chosen
collection. Apps default to the thumbnail grid and remember their layout
separately from ordinary files.

Library's shared project root is labeled **Shared files**; **My files** keeps
each person's private items. Copy and Cut are in the item menu, and
Cmd/Ctrl+C, Cmd/Ctrl+X, and Cmd/Ctrl+V work across folders in the same project,
including after opening an asset and returning. Dropping an item into its
current folder makes no change. Dragging from Trash into a folder restores it
there, preserving nested folders and applying the normal access-change
confirmation. A refused destination leaves the original item in Trash.
Moves show a compact loading indicator with the item count at the bottom of
Library until the request finishes, including moves started by drag-and-drop,
Cut/Paste, the Move dialog, and Undo/Redo. Completion offers Undo; a failed
move shows the error and leaves cut items available to retry.
Selection dragging can start in blank space above the list or its left gutter.
Large listings load additional pages as the list scrolls; the footer reports
the loaded count and provides a retry when the next page fails.

The Library toolbar's **Running tasks** control shows run health for the
current project and branch, along with copies, downloads, and storage cleanup.
Run health shows visible pipelines and connections, their latest recorded
status, and recent pipeline, sync, ingestion, and Data Map runs. Filter the run
list by status or load older pages; select a run to open its existing details
when available. The latest fully successful sync is distinct from the last
sync attempt, which can have failed or completed with failures. A dash means
there is no recorded successful run. Current health refreshes while the panel
is open; use Refresh to reload the run list after paging through older history.
Results respect project capabilities, asset access, and connection visibility.

Sharing searches people and groups together through **Add people or groups**.
General access has three choices:

- **Restricted: only people added below**. Each person or group you add is a
  **Viewer** (opens the item) or an **Editor** (opens and changes it).
- **Everyone in this project can view; people added below can edit**. The
  project keeps using the item while only the named editors change it.
- **Everyone in this project can view and edit**. The default.

Being an item editor never adds authority: the person also needs a project
role that allows edits. People who are not editors of a protected item can
open and use it (run a pipeline, use a model for predictions, use an app) but
cannot change, train, release, archive, comment on, tag or pin it. A function
that a protected pipeline runs is protected with it. A copy of an item does not keep the original's editor
list, so anyone can duplicate protected work and change their copy. Folder
restrictions and security rules still apply. Other recipient types and access
diagnostics remain available under their disclosures.

Document uploads finish storing and scanning the original file before
conversion runs as a durable job under the uploader's current permissions.
The saved file's Convert section shows progress, cancellation, retry, and the
completed document. Cancellation stops subsequent processing at a phase
boundary; already committed work remains. The original file remains available
if conversion fails or is cancelled.

Right-click a tagged value to inspect its sources, lineage, or recorded values.
The source menu stays inside the window and scrolls long chains. In a research
tabset, source links for the current project open as peer tabs, reusing an
existing asset tab. Cmd-click or Ctrl-click keeps the browser's new-tab behavior;
external links and surfaces without a compatible tabset open in a browser tab. A saved workspace tab can
be closed even if its workspace is unavailable. Reopening the chat restores
the tabs you can access.

**Show lineage** opens on the value's **Source trail**. It reads from the top:
the Google Sheet, its tab, the sheet row and the cell the value was read from,
then each table row and transform step it passed through, down to the value.
Each step opens its file, tab, cell, table row or transform. The trail that
ends on the value's own cell comes first. Only rows that contributed to the
value appear. A step with three or fewer source rows opens each one, and a
larger fan-out shows a count to open. The trail shows progress while Lodge
looks up the source rows. Once the lookup finishes, it shows the source or
explains where it stopped, including any tables the viewer cannot open.
**Full lineage** shows the asset graph with the trail's assets in place and
every other input folded into one **+N other inputs** step that opens one
level at a time.

Each trail distinguishes when the connection was checked, when its source
file was synced, when each table version was saved, when a transform last
completed, and when the value was recorded. Timestamps include the viewer's
time zone. The open inspector rechecks freshness every minute and on window
focus. File sync times are recorded only after every table is extracted; a
successfully parsed empty file records an empty table set. Historical versions remain pinned and are labeled when newer data
exists. A tab absent from the latest extraction is flagged; transforms refuse
to refresh from that removed source until their input is corrected. Historical
reads remain available. Source polling and downstream schedules determine the
refresh cadence; a recent connection check does not prove every table is current.

Recorded source columns are shown throughout the trail. SQL projections store
their input-column dependencies with the immutable output schema, including
renames, CTEs, unions, joins and computed expressions. These dependencies name
all possible expression inputs, not which conditional branch supplied a value.
Explicit cell evidence also preserves source row and version. Unsupported or
ambiguous expressions make no column claim; value matches are labeled separately.
Spreadsheet extraction receipts include the content hash and provider modification time. Missing or incomplete receipts are retried on the next sync, even if the local file timestamp is newer. A source change is compared with the extracted provider revision; editing local metadata cannot make changed source content look current.

Opening a cited table row opens its saved version read-only, selects individual
source cells, and offers Previous/Next navigation with a count. Enter and
Shift+Enter move between cells; Escape dismisses navigation. Missing columns
are reported rather than substituted with a full-column selection.

Lodge records this per row. A synced spreadsheet row stores its sheet row,
first column and tab id. A SQL transform reruns its query over the same input
snapshots to record which input rows built each output row, and checks that
both runs return the same rows. A Python transform reports its sources by
returning a `__lodge_row_sources` column whose value lists
`{"input": <input name>, "row_id": <the input row's __row_id>}` for each
source row. Without that column the trail stops at the Python step, and saving
or running the transform returns a warning that says so (`warnings` on the API
and MCP responses; the Python SDK raises a `LodgeWarning` and the TypeScript SDK
calls `console.warn`). Rows
written before this was recorded show where the record ends, and a rerun of
the transform, or the next sync of the sheet, fills it in.

Rerun a chain in upstream order, then materialize its mappings so displayed
values reference the repaired snapshots. Adding row identities or repairing
source references creates a new snapshot even when the business values are
unchanged. An identical rerun with the same references retains the existing
snapshot and row identities. Historical snapshots retain their original evidence.

Document workspaces use the same action toolbar in research and standalone
views: Save, Materialize, version history, Cite, Export, and Info. Users with
`asset.write.content` can edit; other members receive a read-only session.
Materialize waits for the editor to confirm its save before creating an asset.
Collabora must trust the WOPI callback origin: set
`LODGE_COLLABORA_HOST_ALIAS=https://<lodge-host>:443` in the deployment environment
and recreate the Collabora service when changing this value.

Collabora callbacks restore the signed editor user's current permissions,
project organization, and branch before opening a private workspace. They do
not depend on browser cookies. Read-only sessions require document content
access; project metadata access alone does not grant document access. The
editor shows an opening state until Collabora confirms the document loaded,
and offers a fresh-session retry if loading fails or takes unusually long.

Document workspace DOCX reads, revision writes, background text extraction, and materialization use the workspace’s tenant or tenantless-project storage scope, including requests from system administrators and WOPI sessions. Materialization extracts text from the selected saved DOCX revision so it does not depend on the background text cache finishing first.

Run the document-workspace no-wipe smoke after deploying realtime changes or changing CSP/reverse-proxy settings. It uses Playwright against the real web app, seeds a dedicated document workspace through the API, opens the existing workspace in the browser, types a marker, saves, reloads, and confirms the original seeded text plus the marker are both still present.

Install the frontend dev dependencies once on the host:

```bash
npm --prefix frontend ci
npx --prefix frontend playwright install chromium
```

Run against a local-auth deployment:

```bash
LODGE_SMOKE_BASE_URL=https://lodge.your-domain.example.org \
LODGE_SMOKE_EMAIL=admin@example.org \
LODGE_SMOKE_PASSWORD='...' \
LODGE_SMOKE_PROJECT_ID=<project-id-for-smoke-assets> \
node scripts/smoke/smoke-document-workspace-nowipe.mjs
```

For SSO-only deployments, run it headed and complete login in the opened browser:

```bash
LODGE_SMOKE_BASE_URL=https://lodge.your-domain.example.org \
LODGE_SMOKE_MANUAL_LOGIN=true \
LODGE_SMOKE_PROJECT_ID=<project-id-for-smoke-assets> \
node scripts/smoke/smoke-document-workspace-nowipe.mjs
```

Set `LODGE_SMOKE_WORKSPACE_ID=<existing-smoke-workspace-id>` to reuse a known smoke workspace instead of creating a new one each run. Use only a dedicated smoke workspace, because the script intentionally edits and saves the workspace content.

Run the multi-client collaboration smoke after realtime sidecar, auth, or document-workspace editor changes. It logs in an admin and a second local user, opens the same workspace in two admin tabs plus one second-user tab, verifies presence, edits from both users, saves, reloads, and checks the materialized text through the API:

```bash
LODGE_COLLAB_SMOKE_BASE_URL=https://lodge.your-domain.example.org \
LODGE_COLLAB_SMOKE_ADMIN_EMAIL=admin@example.org \
LODGE_COLLAB_SMOKE_ADMIN_PASSWORD='...' \
LODGE_COLLAB_SMOKE_PROJECT_ID=<project-id-for-smoke-assets> \
node scripts/smoke/smoke-document-workspace-collab.mjs
```

By default the collaboration smoke creates a disposable `collab-smoke-...@lodge.local` local user, temporarily grants that user `editor`, promotes it to admin so tenant-scoped deployments can verify a true second browser principal without a tenant-provisioning preflight, and deletes the disposable user during cleanup. To reuse a known test account, set `LODGE_COLLAB_SMOKE_SECONDARY_EMAIL` and `LODGE_COLLAB_SMOKE_SECONDARY_PASSWORD`; the script will use the existing user if the email already exists. Existing users are not promoted unless `LODGE_COLLAB_SMOKE_PROMOTE_SECONDARY=true` is set, and any temporary role/promotion change is restored during cleanup.

Run the transform-source collaboration smoke after transform editor, realtime source, CodeMirror awareness, version-history, diff, restore, or run-flow changes. It opens the same SQL transform in two admin tabs plus one second-user tab, verifies transform presence, exercises realtime reconnect state, edits source from both users, saves, reloads, checks the saved source through the API, creates a checkpoint, opens the diff view, restores the seeded baseline, and runs the restored transform:

```bash
LODGE_TRANSFORM_COLLAB_SMOKE_BASE_URL=https://lodge.your-domain.example.org \
LODGE_TRANSFORM_COLLAB_SMOKE_ADMIN_EMAIL=admin@example.org \
LODGE_TRANSFORM_COLLAB_SMOKE_ADMIN_PASSWORD='...' \
LODGE_TRANSFORM_COLLAB_SMOKE_PROJECT_ID=<project-id-for-smoke-assets> \
node scripts/smoke/smoke-transform-source-collab.mjs
```

By default the transform smoke creates a disposable `transform-collab-smoke-...@lodge.local` local user, temporarily grants that user `editor`, promotes it to admin when needed for tenant-scoped deployments, and deactivates the disposable user during cleanup. To reuse a known transform test account, set `LODGE_TRANSFORM_COLLAB_SMOKE_SECONDARY_EMAIL` and `LODGE_TRANSFORM_COLLAB_SMOKE_SECONDARY_PASSWORD`; any temporary role/promotion change is restored during cleanup.

## Recovering from bootstrap failures

A failed session check shows an error with **Retry** and blocks the authenticated
workspace until the session is verified again. A temporary service or network
failure does not sign the user out; a definitive 401 or 403 still requires sign-in.
Failed chat and project-access loads also expose **Retry**. Project navigation
does not infer permissions while its access check is pending or failed.

## API availability objective

The host monitoring rules use an operator objective of 99.9% of instrumented API
requests avoiding HTTP 5xx. Health and metrics endpoints are excluded by the API
instrumentation. This is a request-success objective, not a contractual uptime
SLA, and does not measure response correctness or streaming completion.

Paired 1-hour/5-minute windows page at 14.4 times the error budget consumption;
6-hour/30-minute windows warn at 6 times. A short-window recovery clears the
alert even while older errors remain in the longer window. Unlike the existing
absolute error-rate alert, these rules also detect failures at low traffic.
No traffic is not counted as success or failure; external availability checks
and missing-scrape alerts cover unreachable services.

## Container logs

`docker logs` loses everything when a container is recreated, which happens on
every upgrade. If you need logs across upgrades, configure a Docker logging
driver or a log shipper on the host.

## Backup and restore

These procedures are for a Compose stack with a local database service. If your
database is a managed Postgres service, use the provider's own backup and
restore as well. The snapshot store, provider backups, WAL-G, and application
object storage are separate recovery layers. Check which are configured on your
deployment before relying on any of them.

### Backup

There are three ways to take an application `pg_dump` snapshot. The storage
destination is selected by `LODGE_BACKUP_STORE`: local `/backups` in the
Compose default, the configured S3-compatible snapshot store, or an Azure Blob
container.

1. **Admin UI** — go to `/admin/backups` and click **Create backup**. Runs synchronously; fine for small-to-medium databases.
2. **Command line** — uses the same configured store, so it also works from cron:

   ```bash
   docker compose exec -T api python -c \
     "from backend.core.ops import backup; print(backup.create_backup().filename)"
   ```

3. **Raw command** — for a self-hosted Compose database, a manual dump can be
   made with:

   ```bash
   docker compose exec -T db pg_dump \
     -U "${POSTGRES_USER:-lodge}" \
     -d "${POSTGRES_DB:-lodge}" \
     --format=custom --no-owner --no-acl \
     > "lodge-$(date -u +%Y%m%d-%H%M%S).dump"
   ```

**Backup role.** A dump must contain every row, and row-level security binds
the schema owner on tables with `FORCE ROW LEVEL SECURITY`. Set
`LODGE_BACKUP_DATABASE_URL` to a login with `BYPASSRLS` and read access to all
data. On Azure Flexible Server the server admin creates it:

```sql
CREATE ROLE lodge_backup LOGIN BYPASSRLS PASSWORD '<strong password>';
GRANT pg_read_all_data TO lodge_backup;
```

Before `pg_dump` starts, every backup checks that row-level security hides no
table from the connecting role and fails at once, naming the tables, if it
would. Without that check pg_dump reads most of the database before it reaches
the blocked table and fails.

In local-store mode, files live in the `backupdata` named volume at `/backups`
inside API and worker containers. In S3 mode they live in the configured
bucket/prefix. In Azure mode they are blobs in the configured container. The scheduled `backup_daily` task and admin UI use the selected
store.

**Size `retention_count` against the volume, not against how many snapshots
feel comfortable.** `pg_dump` writes into the same directory the existing
dumps occupy, so `retention_count × dump size` has to leave room for one more
dump. Set it too high and the volume fills, the dump dies with `No space left
on device`, and because the retention purge only runs after a *successful*
dump, nothing is ever freed: the backups stop and stay stopped. Before each
scheduled dump `backup_daily` now estimates the next file from the largest of
the three most recent complete ones and deletes snapshots only if that
estimate does not fit: unverified files first, then the oldest complete dumps,
never going below two complete files, so the newest good dump is never removed. That keeps an
unattended deployment from wedging itself, but it trims history to do it, so a
`reclaimed` list in the `backup.scheduled` audit event means `retention_count`
is above what the volume can actually hold.

**Partial dumps.** In local-store mode `pg_dump` writes `lodge-<time>.dump.partial`
and the file is renamed to `lodge-<time>.dump` only after `pg_dump` exits 0. At
that moment a sidecar `lodge-<time>.dump.complete` records the final size; a dump
counts as complete only while the sidecar exists and matches the file size. A run
killed mid-dump (for example by a deploy restarting the worker) therefore
leaves only a `.partial`, which the next run removes once it has been idle longer
than `LODGE_BACKUP_TIMEOUT_SECONDS`. The size estimate, `retention_count`, and
space reclaim all consider complete dumps only. Dumps taken before markers
existed are adopted on the next scheduled run when the audit log holds a success
event (`backup.scheduled`, `backup.create`, or `backup.upload`) with the same
filename and byte size; any other file without a marker is treated as unverified
and is the first thing deleted when the volume needs room. The `backup.scheduled`
audit event lists `swept` and `adopted` files alongside `reclaimed`.

Lodge's backup command excludes the optional provider-managed
`postgis_tiger_geocoder` and `postgis_topology` extensions. Managed Postgres
services may install those extensions while denying the application role read
access to their internal tables, which otherwise makes `pg_dump` fail. Lodge
does not use either extension; the core `postgis` extension and all Lodge data
remain in the snapshot.

**Backing up uploaded files:** the api container also mounts `/app/data` for user uploads. Back that up separately:

```bash
docker compose cp api:/app/data "./data-$(date -u +%Y%m%d-%H%M%S)"
```

**A local backup volume is not offsite recovery.** On a single-host Compose
install it shares the host failure domain with application files and often the
database. Use the S3 or Azure backup store or copy verified snapshots off-host, and
rehearse restoring them. For Azure Flexible Server, inspect the provider's
backup retention and redundancy separately; an Azure database restore does
not restore application object storage.

Lodge supports three storage modes for these pg_dump snapshot backups:

| Mode | Settings | Notes |
| --- | --- | --- |
| Local directory | `LODGE_BACKUP_STORE=local`, `LODGE_BACKUP_DIR=/backups` | Default. Uses the shared `backupdata` volume in Docker deployments. |
| S3 / S3-compatible | `LODGE_BACKUP_STORE=s3`, `LODGE_BACKUP_S3_BUCKET=...`, `LODGE_BACKUP_S3_PREFIX=snapshots` | Stores admin/scheduled pg_dump snapshots directly off-host. Supports `LODGE_BACKUP_S3_REGION`, `LODGE_BACKUP_S3_ENDPOINT_URL`, access keys, and optional `LODGE_BACKUP_S3_SERVER_SIDE_ENCRYPTION=aws:kms` + `LODGE_BACKUP_S3_KMS_KEY_ID=...`. The dump is staged in a local temporary file before upload. |
| Azure Blob | `LODGE_BACKUP_STORE=azure`, `LODGE_BACKUP_AZURE_ACCOUNT_URL=https://<account>.blob.core.windows.net`, `LODGE_BACKUP_AZURE_CONTAINER=db-backups` | Streams `pg_dump` straight into a block blob; nothing is staged on local disk. Authenticates with the workload identity (`DefaultAzureCredential`), never a key or SAS. See below. |

Snapshot backup S3 storage is intentionally separate from application object storage (`LODGE_OBJECT_STORAGE_*`) and from WAL-G/PITR (`WALG_*`). Database dumps are global operational artifacts, not tenant-scoped document blobs.

#### Azure Blob snapshot store

With `LODGE_BACKUP_STORE=azure`, `pg_dump` writes to a pipe and Lodge uploads
the output as 64 MiB staged blocks to `<container>/lodge-<UTC time>.dump`. The
block list is committed only after `pg_dump` exits 0 within
`LODGE_BACKUP_TIMEOUT_SECONDS`, and the commit carries the blob metadata
`lodge_complete=true` and `size_bytes=<bytes>`. A failed, timed-out, or killed
run commits nothing; its uncommitted blocks never form a blob and Azure
discards them after seven days. A blob counts as a complete backup only while
both metadata keys are present and `size_bytes` equals its length, the same
rule the local store applies to its `.complete` marker. `retention_count`
counts complete blobs, and older ones are deleted only after a new dump has
committed. The local-disk steps of the scheduled task (partial sweep, adoption
of pre-marker dumps, and space reclaim) do nothing in this mode because there
are no local files.

Blobs are written at the Hot tier explicitly. A storage account whose default
tier is Cool would otherwise bill each daily dump for 30 days after retention
deletes it.

Settings:

- `LODGE_BACKUP_AZURE_ACCOUNT_URL`: bare `https://<account>.blob.core.windows.net`
  endpoint. A URL with a query string (a SAS token) or embedded credentials is
  rejected; `http://` is accepted only for a local emulator on `127.0.0.1` or
  `localhost`.
- `LODGE_BACKUP_AZURE_CONTAINER`: dedicated container, default `db-backups`.

The identity that runs the backup needs `Storage Blob Data Contributor` on
that container.

Streamed custom-format dumps carry no per-table data offsets. `pg_restore`
handles that by reading the archive sequentially; a restore from a downloaded
file, including `pg_restore -j`, still works.

Verification (`backup_verify_daily` and the admin verify action) streams the
blob into `pg_restore --list`, which exits after reading the table of
contents, so only the first few megabytes are downloaded. The admin download
endpoint streams the blob to the browser.

To list or copy dumps from the command line, run the fetch tool inside any
Lodge container that has the backup settings:

```bash
docker compose exec -T scheduler python -m backend.scripts.ops.backup_fetch --list
docker compose exec -T scheduler python -m backend.scripts.ops.backup_fetch \
  lodge-20261011-030012.dump --output /tmp/lodge.dump
```

`--output -` writes the dump to stdout instead, for piping into `pg_restore`.
Copying to a file is refused when the destination disk lacks the dump size
plus 1 GiB, and the tool only serves complete backups.

If a self-hosted operator chooses host cron instead of the scheduled task,
use one backup schedule and monitor its failures. For example:

```cron
0 3 * * * cd /opt/lodge && docker compose -f docker-compose.core.yml exec -T api python -c "from backend.core.ops import backup; backup.create_backup()" >> /var/log/lodge-backup.log 2>&1
# If using the local store, separately copy and verify the snapshots off-host.
```

### Restore

This replaces the whole database with the contents of a dump. It is for the
Compose database only; managed Postgres services restore to a new server.

**Restore is CLI-only by design.** The admin UI does NOT expose a restore button. Restoring while the api container is running risks corruption: Redis caches stale foreign keys, in-flight pipeline runs write to tables that pg_restore is about to drop, the ORM session keeps dangling connections.

```bash
# The dump must be in the /backups volume. To bring one in from elsewhere, run
# this while the stack is up:
#   docker compose cp ./lodge-20260407-120000.dump api:/backups/
BACKUP=lodge-20260407-120000.dump

# 1. Check that the file is a readable dump
docker compose exec -T api pg_restore --list "/backups/$BACKUP" | head

# 2. Stop everything that writes. Keep db and redis running. With the full
#    Compose file, also stop its other worker services and nginx.
docker compose stop api worker scheduler

# 3. Replace the database. This deletes its current contents.
docker compose exec -T db dropdb -U lodge --force lodge
docker compose exec -T db createdb -U lodge lodge
docker compose run --rm --no-deps -T -e BACKUP="$BACKUP" api sh -c \
  'pg_restore --no-owner --no-acl --dbname "$LODGE_DATABASE_MIGRATION_URL" "/backups/$BACKUP"'

# 4. Clear cached state and queued jobs that refer to the old database
docker compose exec -T redis redis-cli FLUSHALL

# 5. Start again
docker compose up -d
curl -fsS http://127.0.0.1:8000/healthz/ready
```

Replace `lodge` if you changed `POSTGRES_USER` or `POSTGRES_DB`.

`pg_restore` runs from the API image because its Postgres client is newer than
the server and writes a dump format the database container's own `pg_restore`
cannot read. For the same reason it reports one error, `unrecognized
configuration parameter "transaction_timeout"`, and exits with status 1. That
error is harmless. Any other error means the restore is incomplete: do not start
the API until it is resolved.

In the core stack, `docker compose up -d` runs `migrate` again, which applies
newer migrations and grants the `lodge_app` role access to the restored tables.
With the full Compose file, rerun
[the role provisioning step](deploying.md#separate-runtime-database-role)
yourself.

To restore uploaded files as well:

```bash
docker compose cp ./data-YYYYMMDD-HHMMSS/. api:/app/data
```

After a restore, sign in, open a project, and open a document before you call it
finished. Practise this on a separate machine before you need it.

### Point-in-time recovery (PITR) — operator configuration

The built-in `pg_dump` backups are complete-snapshot backups. They let you restore to the moment the dump was taken. For **point-in-time recovery** (restore to any second between two backups), you need continuous WAL archiving. Lodge does not configure this automatically — it is an operator responsibility.

One self-hosted approach uses [WAL-G](https://github.com/wal-g/wal-g).
Install a version pinned for the deployment and verify its release checksum
before placing the binary in the database and API images. Record that version
with the deployment. The commands below describe the required configuration;
they are not a complete installer:

```bash
# 1. Add to your .env or docker-compose.override.yml:
# WALG_S3_PREFIX=s3://your-bucket/wal
# AWS_ACCESS_KEY_ID=...
# AWS_SECRET_ACCESS_KEY=...

# 2. Configure postgresql.conf inside the db container:
# archive_mode = on
# archive_command = 'wal-g wal-push %p'
# archive_timeout = 60

# 3. Take a base backup before WAL archiving is useful:
# wal-g backup-push ${PGDATA}
```

**Bound the archive with lifecycle retention.** WAL archives grow continuously.
For S3-backed WAL-G, add a lifecycle rule to the archive prefix before enabling
continuous archiving. Tune the window to your recovery policy; short-lived dev
archives might use 1-7 days, while production should match the approved PITR
window and audit requirements.

The following `put-bucket-lifecycle-configuration` example replaces the
bucket's entire lifecycle configuration. Read and merge any existing rules
before applying it; do not erase unrelated retention policies.

```bash
aws s3api put-bucket-lifecycle-configuration \
  --bucket your-bucket \
  --lifecycle-configuration '{
    "Rules": [{
      "ID": "expire-wal-archive",
      "Status": "Enabled",
      "Filter": {"Prefix": "wal/"},
      "Expiration": {"Days": 7},
      "NoncurrentVersionExpiration": {"NoncurrentDays": 7},
      "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1}
    }]
  }'
```

For full WAL-G configuration, PITR restore instructions, and Docker integration, see the [WAL-G documentation](https://github.com/wal-g/wal-g/blob/master/docs/PostgreSQL.md). The `lodge_db` container runs on Postgres 16; use the matching WAL-G binary.

#### Verifying PITR is configured: `GET /api/admin/dr/readiness`

After applying the WAL-G + Postgres config above, hit the readiness endpoint to confirm every gate is green:

```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/dr/readiness
```

The response is structured per gate so an operator can see which precondition is missing without reading Postgres logs:

| Gate                  | What it checks                                                       | Failure means                                                                                              |
| --------------------- | -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `wal_level`           | `pg_settings.wal_level` is `replica` or `logical`                    | The cluster is not emitting recoverable WAL — fix in `postgresql.conf` and restart.                        |
| `archive_mode`        | `pg_settings.archive_mode` is `on` or `always`                       | WAL is generated but never shipped — set `archive_mode=on` and restart (full restart, not reload).         |
| `archive_command`     | Non-empty, or `archive_library` is set (PG15+)                       | The archiver has nowhere to send WAL. Set `archive_command='wal-g wal-push %p'` (or equivalent).           |
| `max_wal_senders`     | At least 1                                                           | Base-backup probes (WAL-G `backup-push`, `pgbackrest stanza-create`) cannot attach.                        |
| `pg_stat_archiver`    | Most recent attempt succeeded; not stale beyond `2× archive_timeout` | Either the cluster is idle (a warning, not a failure) or the archiver is hitting a credentials/disk error. |
| `archive_destination` | A WAL-G or pgBackRest env var is set in the API container            | Advisory only — Postgres may still archive to a filesystem path; the warning prompts operators to verify.  |
| `archive_retention`   | S3 WAL-G archives have lifecycle expiration covering the archive prefix | Without retention, WAL and old object versions can grow indefinitely and create runaway storage costs.     |

`ready=true` means every gate is `ok` or `warning`. Any `failed` gate flips `ready=false`. The endpoint is admin-only and writes a `dr.readiness.probe` audit event on every call.

This endpoint only validates _configuration_. The actual restore drill is a separate operator tool.

#### Triggering and tracking base backups: `/api/admin/dr/walg/...`

Once the readiness gates are all green, base backups still need an external trigger — Postgres does not run them itself. Lodge ships a wrapper around WAL-G that:

- Detects whether `wal-g` is callable from the api container.
- Lists base backups recorded by Lodge (manually-triggered or scheduled) alongside the WAL-G archive's own listing.
- Triggers a synchronous `wal-g backup-push` and writes the outcome to the `walg_base_backups` table for the DR dashboard to render.

**Install wal-g into the api container.** The Lodge wrapper looks for `wal-g` in PATH; override with `LODGE_WALG_BIN=/opt/wal-g/wal-g` if you install it elsewhere. The simplest install is to extend the `api` image in your `docker-compose.override.yml`:

```Dockerfile
# docker/Dockerfile.api-walg
FROM your-lodge-api-image:tag
COPY --chmod=0755 verified-wal-g /usr/local/bin/wal-g
```

`verified-wal-g` is the pinned, checksum-verified binary for the image's
architecture and PostgreSQL major version; keep its version in the deployment
record.

Then in `docker-compose.override.yml`, point the api/scheduler services at this image. The same env vars that drive the db-side `archive_command` (e.g. `WALG_S3_PREFIX`, `AWS_ACCESS_KEY_ID`) must also be present in the api container so `backup-push` can ship to the archive.

**Status probe.** Reports whether the binary is callable and which archive destination is configured:

```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/dr/walg/status
```

**List runs and archive.** Two arrays: `runs` is what Lodge has tracked, `archive` is what `wal-g backup-list --json` reports. Discrepancies are operationally meaningful — a run in `runs` with no matching `archive` entry usually means the archive entry was manually deleted.

```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/dr/walg/base-backups
```

**Trigger a base backup.** Synchronous; the response carries success/failure inline. The endpoint refuses to start while another run is still `running` — clear the stuck row first.

```bash
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/dr/walg/base-backups
```

The wrapper caps at a 2-hour timeout. Larger clusters whose base-backup exceeds typical LB idle timeouts should run the same tracked code path from a host cron via the bundled CLI:

```bash
# /etc/cron.d/lodge-walg-base-backup
0 2 * * * deploy cd /opt/lodge && docker compose exec -T api \
  python -m backend.scripts.ops.walg_base_backup \
  >> /var/log/lodge-walg.log 2>&1
```

Both paths insert into the same `walg_base_backups` table so the DR dashboard sees both manual triggers and scheduled runs.

**Clear a stuck `running` row.** If an api crash leaves a row in `running` forever, the trigger endpoint will return 409 indefinitely. Confirm no wal-g process is still running on the api container, then:

```bash
curl -X DELETE -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/dr/walg/base-backups/running
```

This marks every stuck row as `failure` with an explanatory note and audits the action (`walg.base_backup.cleared`).

Audit events: `walg.base_backup.start`, `walg.base_backup.complete` (outcome=success|failure), `walg.base_backup.cleared`. Stderr from wal-g is redacted before persistence — AWS access keys, Postgres URI passwords, and any process env value whose name implies secret (e.g. `AWS_SECRET_ACCESS_KEY`, `AZURE_STORAGE_ACCESS_KEY`, `WALG_LIBSODIUM_KEY`, `PGPASSWORD`) — but the full output remains in the api container's logs for operator triage.

#### Restore drills

Continuous WAL push + scheduled base backups give you a _theoretical_ PITR; a periodic restore drill gives you the proof. Lodge ships a recorder and verifier (`backend/core/ops/pitr_drill/`). You provide the script that restores the archive into an isolated database.

The drill flow:

1. Your script restores the latest WAL-G base backup and WAL stream into a fresh, isolated Postgres container.
2. Lodge's CLI verifies the restored cluster against these gates:
   - `alembic_version_table` exists with exactly one well-formed migration revision
   - that revision matches the _current_ alembic head (catches base backups that predate a recent migration)
   - `users` / `projects` / `documents` are queryable
   - `users` has at least one row
   - `pg_catalog` is intact (a corrupt restore breaks `pg_proc`)
3. The drill row in `pitr_restore_drills` records status, target time, observed alembic revision, row counts, and a redacted failure summary.

**Run the verifier** against any restored isolated database:

```bash
docker compose exec api python -m backend.scripts.ops.pitr_restore_drill verify \
  --target-url postgresql://postgres@drill-host:5435/postgres
```

Exit codes: `0` = drill passed every gate, `1` = at least one check failed, `2` = drill could not start (engine-level error).

**Read drill history** via the admin endpoints:

```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/dr/restore-drills
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/dr/restore-drills/$DRILL_ID
```

The admin DR dashboard shows the most-recent drill outcome alongside the WAL-G archive freshness.

#### Encrypted tenant export schedules

Lodge can periodically export each tenant's data as an encrypted ZIP archive, retain it for a configurable window, and stream the encrypted bytes back to an admin on demand. The archives are designed for off-host DR storage and tenant hand-off scenarios.

**Generate and configure the encryption key.** Tenant exports refuse to run without one — Lodge will never write a multi-tenant data archive in plaintext.

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# → <generated-key>

# Add to your .env:
# LODGE_TENANT_EXPORT_ENCRYPTION_KEY=<generated-key>
```

Store this key in your secret manager. **Lodge encrypts with it but does not decrypt** — operators decrypt client-side after download, which means a misconfigured Lodge can't accidentally serve plaintext to an admin's browser.

**Set a per-tenant schedule.** Each tenant gets its own cron + retention window.

```bash
curl -X PUT -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "cron": "0 4 * * 0", "retention_days": 30}' \
  https://your-host/api/admin/tenants/$TENANT_ID/export-schedule
```

The dispatcher tick (every 15 min by default, controlled by `LODGE_SCHEDULED_TENANT_EXPORTS_CRON`) walks every active schedule and fires those whose cron is due since last run. Each successful run also applies the schedule's `retention_days` window.

**Trigger a one-off export.** Useful when a tenant requests a hand-off archive between scheduled runs.

```bash
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/tenants/$TENANT_ID/exports/run-now
```

**List + download exports.**

```bash
# List recent exports for a tenant
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/tenants/$TENANT_ID/exports

# Download the encrypted archive
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  -o tenant-export.zip.fernet \
  https://your-host/api/admin/tenants/$TENANT_ID/exports/$EXPORT_ID/download

# Decrypt client-side using the same key Lodge encrypted with
python -c "
from cryptography.fernet import Fernet
import sys
key = b'<generated-key>'
sys.stdout.buffer.write(Fernet(key).decrypt(open('tenant-export.zip.fernet', 'rb').read()))
" > tenant-export.zip
```

The decrypted archive is a regular ZIP with a self-describing `manifest.json` plus one JSON file per tenant-scoped table.

Audit events: `tenant_export.schedule.upserted`, `tenant_export.schedule.deleted`, `tenant_export.run_now`, `tenant_export.scheduled`, `tenant_export.downloaded`, `tenant_export.validated`. Each export row carries the first 8 bytes of `sha256(encryption_key)` as a fingerprint so operators can verify which key was used without storing the key itself.

#### Validating an archive without a full restore

A periodic restore drill takes hours; an archive sitting in cold storage for six months is a black box until someone tries to use it. The validator confirms a stored archive is structurally restorable in seconds: decrypt, ZIP integrity, manifest schema, per-table row counts, originating tenants row.

**Validate via the admin endpoint** (uses the configured Fernet key):

```bash
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/tenants/$TENANT_ID/exports/$EXPORT_ID/validate
# {
#   "passed": true,
#   "manifest_tenant_id": "...",
#   "table_count": 47,
#   "total_row_count": 12894,
#   "checks": [
#     {"name": "size_limit", "passed": true, "detail": "..."},
#     {"name": "decrypt", "passed": true, "detail": "..."},
#     ...
#   ]
# }
```

**Validate off-host via the CLI** (useful for archives in cold storage that pre-date a key rotation, since the endpoint always uses the _current_ configured key):

```bash
python -m backend.scripts.ops.validate_tenant_export \
  --archive /path/to/tenant-export.zip.fernet \
  --key /path/to/historical-key.txt
```

The `--key` flag accepts either a path (preferred — keys on the command line land in shell history) or the literal string. CLI exits 0 on full pass, 1 if any gate failed, 2 if it couldn't read the archive.

The validator caps each archive at 2 GiB encrypted / 4 GiB plaintext / 1024 manifest tables by default (`LODGE_TENANT_EXPORT_MAX_ARCHIVE_BYTES`, `LODGE_TENANT_EXPORT_MAX_DECRYPTED_BYTES`, `LODGE_TENANT_EXPORT_MAX_MANIFEST_TABLES`). A tampered archive that exceeds any cap fails at the corresponding gate before the validator allocates the decrypt buffer — protects the api from a high-ratio compression bomb in a compromised bucket.

### Object storage versioning and cross-region replication

To keep retained documents, table archives, and recovery artifacts off the API
host, configure one cloud object-storage backend. Azure uses identity-first
authentication:

```bash
LODGE_OBJECT_STORAGE_BACKEND=azure
LODGE_OBJECT_STORAGE_AZURE_ACCOUNT_URL=https://youraccount.blob.core.windows.net
LODGE_OBJECT_STORAGE_AZURE_CONTAINER=lodge-objects
```

Locally, `DefaultAzureCredential` consumes the active `az login`. On Azure,
assign the Lodge workload's managed identity `Storage Blob Data Contributor` on
the container. On another cloud or a VPS, supply a least-privilege Azure service
principal through the standard `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, and
`AZURE_CLIENT_SECRET` environment variables. Signed download URLs additionally
require permission to request a user delegation key, supplied by `Storage Blob
Delegator` at the storage-account scope. A connection string can be set with
`LODGE_OBJECT_STORAGE_AZURE_CONNECTION_STRING`, but managed identity avoids a
durable account secret.

#### Enabling tenant-scoped keys on an existing deployment

`LODGE_OBJECT_STORAGE_TENANT_SCOPED=true` changes the physical key for every
application object from `<logical-key>` to
`tenants/<tenant-id>/<logical-key>` (or
`tenantless-projects/<project-id>/<logical-key>` for a project with no
tenant). The scoped backend has no flat fallback, so objects written before the
switch must be migrated. A flat blob is not deleted or corrupt when a scoped
read cannot find it; it is simply at the legacy key.

Run the ownership-aware audit from the API runtime first. The command is a dry
run unless `--apply` is present, and reports counts per category:

```bash
python -m backend.scripts.ops.object_storage_migrate_legacy_tenant_objects --strict
python -m backend.scripts.ops.object_storage_migrate_legacy_tenant_objects --apply --strict
```

The migration covers every object a live row references: tenant logos
(tenants whose branding has `logo_content_type`), workspace thumbnails
(`workspace_thumbnails.object_key`), asset avatars (`asset_avatars.object_key`),
files (`files.blob_key` plus earlier revisions recorded in file
`asset_versions` snapshots), and DataTable blobs (archives, transactions and
file entries), on Main and every branch. Use `--category <name>` (repeatable)
to run a subset and `--project-id <uuid>` to repair one project before a
deployment-wide pass; a project-narrowed run skips tenant logos.

Every destination comes from the referencing database row, never from caller
input or key parsing. A row whose key lies outside its owner's namespace, or
whose tenant disagrees with its project's tenant, is reported as `rejected`
and never copied; the command then exits 2. Avatars and DataTables of a
tenantless project are rejected too, because their readers bind only a tenant
scope and a copy would remain unreadable. Storage-operation metering is
bypassed so the repair neither bills tenants nor stalls on an exhausted
operation allowance; storage-capacity admission still applies to every copy. The migration does not overwrite
existing scoped objects and never deletes the flat source. Encrypted objects
are streamed through the configured encryption wrapper so the destination
ciphertext is authenticated against its new scoped key; copying ciphertext
directly in the cloud provider is invalid for key-bound encryption.

Network-graph projection artifacts, public-graph artifacts and entity-resolution
checkpoints are not migrated: their readers treat a missing blob as a cache
miss and rebuild it on the next read or run.

After `--apply`, rerun the dry run with `--strict`. Exit code 0 means every
referenced object is present in the scoped namespace. `missing_both`
means neither the tenant-scoped nor legacy flat key exists and requires a
backup, connector replay, or provenance-based source recovery. Do not add a
runtime fallback from scoped reads to flat keys: without database ownership
context that would weaken tenant isolation.

Azure Storage encrypts blob data at rest by default. Enable blob versioning,
soft delete, lifecycle rules, and geo-redundancy through Azure Policy or the
storage-account management plane; Lodge's readiness probe deliberately uses a
least-privilege data-plane identity and reports those settings as uninspected.

When Iceberg is enabled, Azure is also a direct warehouse backend. Lodge uses
`abfss://<container>/<prefix>` through PyIceberg/PyArrow, so large table files
remain in Blob Storage rather than `/app/data`. See the
[external data-plane runbook](external-data-plane.md) for splitting PostgreSQL,
Redis, OpenSearch, and worker compute away from the API host as well.

If you use the S3 object storage backend (`LODGE_OBJECT_STORAGE_BACKEND=s3`), enable versioning and replication at the bucket level for durability beyond single-datacenter failures. Lodge itself has no configuration for these — they are pure S3/MinIO settings.

**AWS S3:**

```bash
# Enable versioning
aws s3api put-bucket-versioning \
  --bucket your-lodge-bucket \
  --versioning-configuration Status=Enabled

# Add a lifecycle rule to expire non-current versions after 30 days
# (prevents unbounded storage growth from deleted objects)
aws s3api put-bucket-lifecycle-configuration \
  --bucket your-lodge-bucket \
  --lifecycle-configuration '{
    "Rules": [{
      "ID": "expire-old-versions",
      "Status": "Enabled",
      "NoncurrentVersionExpiration": {"NoncurrentDays": 30}
    }]
  }'

# Cross-region replication requires a destination bucket and an IAM role.
# See https://docs.aws.amazon.com/AmazonS3/latest/userguide/replication.html
```

**MinIO (self-hosted):**

```bash
mc version enable myminio/lodge-bucket
mc ilm rule add --noncurrent-expire-days 30 myminio/lodge-bucket
```

No Lodge restart is needed after enabling versioning — the S3 backend calls standard `PutObject` / `GetObject` which behave identically on versioned buckets.

### Tenant data export archive

Sysadmins can download a full ZIP archive of a single tenant's data from the admin API:

```bash
curl -H "Authorization: Bearer <admin-token>" \
  "https://your-host/api/admin/tenants/<tenant-id>/export-archive" \
  -o tenant-export.zip
```

The archive contains:

| File                  | Contents                                                   |
| --------------------- | ---------------------------------------------------------- |
| `manifest.json`       | Export metadata (generated_at, tenant_id, counts)          |
| `tenant.json`         | Tenant row (name, slug, status, settings)                  |
| `users.json`          | All users in the tenant                                    |
| `projects.json`       | All projects                                               |
| `publications.json`   | All published datasets with payloads and citation metadata |
| `assets_summary.json` | Per-kind asset counts across all projects                  |

This is a **logical export** of metadata — it does not include raw document text, datatable rows, or object-storage blobs. For a full data dump use the pg_dump backup route combined with `docker compose cp api:/app/data .` for uploads.

## DR validation: RPO and RTO

This section describes the application-level DR checks and a self-hosted
WAL-G path. Do not present WAL-G history, tenant exports, or a green application
DR page as proof that provider backups or object storage can be restored.

### Definitions

- **RPO (Recovery Point Objective)** is the maximum amount of data the deployment is allowed to lose during a disaster. RPO=15min means the most recent 15 minutes of changes can be lost; older data must be recoverable.
- **RTO (Recovery Time Objective)** is the maximum time the deployment is allowed to be unavailable during a disaster. RTO=2h means the system must be back online within 2 hours of declaration.

These are _targets_. Lodge gives operators the signals to _measure_ whether they meet them; it does not set the targets for you.

### Recovery evidence by configuration

Both numbers depend on the deployed database, archive, storage, network, and
measured restore. These are possible configurations, not achieved objectives:

| Configuration | Data-loss evidence | Recovery-time evidence |
| --- | --- | --- |
| Lodge `pg_dump` snapshots | Latest verified snapshot and its off-host copy | Timed database, files, and application restore |
| Self-hosted WAL-G | Latest replayable WAL and completed base backup | Timed isolated PITR and application smoke |
| Azure Flexible Server native backup | Provider-reported restore window and latest completed backup | Timed isolated provider restore and application smoke |

The following Lodge surfaces apply only when their corresponding feature is
configured and running:

- Readiness gates confirm the cluster is _configured_ for PITR (`GET /api/admin/dr/readiness`)
- Base-backup history shows the _measured_ backup cadence (`GET /api/admin/dr/walg/base-backups`)
- Restore drills prove the archive _actually_ restores (`backend.scripts.ops.pitr_restore_drill`)
- Object-storage gates report bucket-side durability (versioning, replication, lifecycle, default encryption)
- Object-storage drills prove blobs read back from the configured backend
- Encrypted tenant exports + validation can add a separate tenant archive path
- Lodge DR alerts report the configured Lodge checks; provider-backup alerts
  require separate provider monitoring

### Self-hosted WAL-G validation runbook (quarterly)

Schedule this for a self-hosted installation that actually has WAL-G
configured. The commands below do not test a managed Postgres provider's own
backups.

**1. Confirm RPO inputs are healthy (5 min)**

```bash
# PITR config gates — every gate ok or warning, no failed
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/dr/readiness | jq '.ready, .gates[] | select(.status == "failed")'

# Base-backup freshness — most recent success within 36h (or your window)
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/dr/walg/base-backups | jq '.runs[0]'
```

If `ready=false` or the most recent base backup is stale, the deployment's _theoretical_ RPO is broken before the rehearsal even starts. Stop and fix.

**2. Run a PITR restore drill (15-60 min depending on cluster size)**

```bash
# After restoring the archive into an isolated Postgres
docker compose exec api python -m backend.scripts.ops.pitr_restore_drill verify \
  --target-url postgresql://postgres@drill-host:5435/postgres
```

The verifier checks `alembic_version`, core tables, that users exist, that `pg_catalog` is intact, and that the Alembic head matches. A passed drill is evidence that the current archive can be restored.

**3. Run an object-storage restore drill (1 min)**

```bash
docker compose exec api python -m backend.scripts.ops.object_storage_restore_drill run
```

The drill samples N representative blobs and reads each back. A passed drill is evidence that the storage layer is durably serving bytes that landed on it months ago.

**4. Validate the most recent encrypted tenant export (10 sec per tenant)**

```bash
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" \
  https://your-host/api/admin/tenants/$TENANT_ID/exports/$EXPORT_ID/validate
```

Or from cold storage with the historical key:

```bash
python -m backend.scripts.ops.validate_tenant_export \
  --archive /path/to/tenant-export.zip.fernet \
  --key /path/to/historical-key.txt
```

**5. Time the failover end-to-end** (RTO measurement)

This is the only step that requires a deliberate outage. Pick a low-traffic window. Stop the production stack, restore from the most recent backup + replay WAL to the target time, bring the stack back up, sign in and open a document, and time it from declaration → API healthcheck green.

The measured number is your RTO. If it exceeds your target, scale up the restore parallelism (WAL-G's `WALG_DOWNLOAD_CONCURRENCY` is the usual lever) or move to a warm-standby topology.

### Optional shared-SaaS validation (per tenant)

Only when a separately scoped deployment operates Lodge as shared SaaS:

- The **provider** runs the self-hosted runbook above against the SaaS infrastructure (the cluster itself).
- The **tenant** validates only the surfaces they control:
  - Confirm the provider has an active export schedule for their tenant via `GET /api/admin/tenants/{id}/export-schedule`
  - Periodically download the encrypted archive (their own `LODGE_TENANT_EXPORT_ENCRYPTION_KEY` decrypts it client-side)
  - Run `validate_tenant_export` against an off-host copy to confirm key + archive still pair

This split keeps the SaaS provider's infrastructure opaque to the tenant while still giving the tenant a verifiable copy of their own data they can independently restore elsewhere.

### Continuous validation: DR alerts

Quarterly drills catch regressions you notice. The alert dispatcher (`backend/core/ops/tasks/compliance/dr_alerts.py`) catches the ones you don't:

| Rule                      | Fires when                                                                                              | Severity |
| ------------------------- | ------------------------------------------------------------------------------------------------------- | -------- |
| `dr.stale_backup`         | Last successful base backup older than `LODGE_DR_STALE_BACKUP_THRESHOLD_HOURS` (default 36)             | critical |
| `dr.archiver_failure`     | `pg_stat_archiver` shows a failed WAL push within `LODGE_DR_ARCHIVER_FAILURE_WINDOW_HOURS` (default 1)  | critical |
| `dr.replication_disabled` | Object-storage readiness reports a failed gate (e.g. replication rules exist but every one is Disabled) | warning  |
| `dr.drill_failure`        | The most recent PITR or object-storage drill finished as `failure`                                      | warning  |

The dispatcher runs every 15 min; alerts route through the same channels as every other Lodge alert (Slack, PagerDuty, generic webhook) configured under `/admin/alert-channels`. Fingerprints are stable for the same persistent failure so on-call sees one page per incident, not one per tick.

### Audit evidence pack

For a SOC2 / HIPAA / similar audit, capture this evidence each quarter:

| Artifact                         | How to capture                                                                                                              |
| -------------------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| RPO posture screenshot           | `/admin/dr` dashboard at quarter start — header tiles + PITR gates table                                                    |
| Base-backup history              | `GET /api/admin/dr/walg/base-backups` JSON dump, last 90 days                                                               |
| PITR drill results               | `GET /api/admin/dr/restore-drills` JSON dump, last 90 days                                                                  |
| Object-storage drill results     | `GET /api/admin/dr/object-storage/restore-drills` JSON dump, last 90 days                                                   |
| Tenant export validation results | Per-tenant `POST /api/admin/tenants/{id}/exports/{eid}/validate` outputs                                                    |
| Recovery validation results      | Base-backup, PITR, object-storage restore-drill, and tenant-export validation outputs                                       |
| Alert history                    | `walg.base_backup.*`, `dr.readiness.probe`, `tenant_export.*`, and any `dr.*_alerts` rows from the audit log for the period |
| Manual failover drill            | Timestamped notes from step 5 of the self-hosted runbook above (declaration time → API green)                               |
| SOC 2 control rollup             | `GET /api/admin/compliance/controls` JSON dump (also surfaced at `/admin/compliance-controls`)                              |

The retention window on `walg_base_backups`, `pitr_restore_drills`, and `object_storage_restore_drills` rows is uncapped by default — operators can prune via direct SQL once the audit pack is captured. Audit-log retention follows the cluster's `LODGE_RETENTION_DAYS` (default 30 days; bump to your audit window length).

### SOC 2 controls dashboard

The Admin UI page at `/admin/compliance-controls` (and the underlying `GET /api/admin/compliance/controls` endpoint) maps each implemented control to its current evidence source and status. The four-state status is intentional:

- `implemented` — control is wired AND its evidence source is fresh (within the documented cadence: daily base backup, monthly PITR drill, weekly object-storage drill, hourly audit-chain verification).
- `degraded` — control is wired but evidence is stale or partially failing. Most often a scheduled task slipped or a drill is overdue. Investigate before the next audit window closes.
- `not_implemented` — required setting is unset (e.g. `LODGE_TENANT_EXPORT_ENCRYPTION_KEY` empty) or the scheduled task is disabled.
- `manual_attestation` — control exists outside the application (TLS termination at nginx, code-deploy review process). The dashboard surfaces these so an auditor can see what they need to confirm out-of-band.

Polling the endpoint emits an `admin.soc2.controls` audit event so every read is itself recorded in the tamper-evident chain. The download-JSON button produces an auditor-ready snapshot keyed by collection timestamp; bundle it with the per-quarter evidence pack above.

### What to do when validation finds a problem

A failed drill or a fired alert is not an emergency — it's the system working. The triage path:

1. **Stop the bleeding** — does the failure block real data writes? PITR misconfiguration doesn't, but a `dr.archiver_failure` alert means new WAL is not being shipped and the RPO clock is freezing on every minute that passes.
2. **Reproduce locally** — re-run the relevant readiness probe / drill with the operator's full credentials. Most failures are credential or permission drift in the storage backend, not a Lodge bug.
3. **Fix the underlying gate** — see the per-section docs above for the actual remediation. Almost every fix is "set the right env var, restart the right container, re-run the drill."
4. **Re-run the drill** — confirm the fix took. Capture the post-fix drill row as part of the audit evidence so the audit pack shows "found, fixed, verified."
5. **Add to the runbook** — if the failure mode wasn't anticipated, add it to your operator runbook so the next person hits a known signal instead of a fresh investigation.

## Secrets rotation runbook

Lodge wraps every operator-facing secret (connector credentials, webhook signing secrets, audit-destination auth headers, tenant OIDC client secrets, MFA TOTP secrets, alert channel tokens, etc.) in Fernet ciphertext keyed off `LODGE_SECRET_KEY`. Rotating the env var without re-encrypting the rows leaves every encrypted column unrecoverable. The admin endpoints automate the rotation safely.

### When to rotate

- Compliance schedule (annual or per-policy).
- Suspected key compromise.
- Operator key-management hygiene after a personnel change with secret access.

### Pre-flight: capture the current key as the previous

Before changing any env, copy the current `LODGE_SECRET_KEY` value into a holding spot — a deploy-system secret store, password manager, or short-lived shell variable. The rotation tool needs it to decrypt the rows already in production.

### Procedure

1. **Baseline health check.** Run `GET /api/admin/secrets/health` — confirm `healthy: true` and zero `total_undecryptable`. If anything is undecryptable here, investigate before rotating; rotation amplifies the existing breakage.

2. **Roll the env vars and restart.** In your deployment env:
   - Set `LODGE_PREVIOUS_SECRET_KEY` to the OLD value.
   - Set `LODGE_SECRET_KEY` to the NEW value.
   - Restart the API + worker containers so both pick up the new env.

3. **Re-encrypt every row.** Run `POST /api/admin/secrets/reencrypt`. The endpoint:
   - Reads `LODGE_PREVIOUS_SECRET_KEY` from the env on every call (never persisted to a row, never logged).
   - Iterates every registered encrypted column. Per row: try the current key first, skip if it works; otherwise decrypt with the previous key and re-wrap.
   - Returns per-category counts: `total`, `rewrapped`, `skipped_already_current`, `skipped_null`, `failed`.
   - Idempotent — re-running after a partial failure completes the remaining rows without disturbing the rotated ones.

4. **Post-flight health check.** Run `GET /api/admin/secrets/health` again. `total_undecryptable` should be zero. If non-zero, drill into the per-category breakdown to find which rows still hold previous-key ciphertext, and re-run reencrypt; if rows persist as undecryptable under both keys, those rows are corrupted and need hand-investigation.

5. **Drop the previous key.** Once health is clean, remove `LODGE_PREVIOUS_SECRET_KEY` from the deployment env and restart. Leaving it set is a passive risk — the value is the master key for any pre-rotation backups.

### Audit trail

Every health probe emits `admin.secrets.health` and every rotation pass emits `admin.secrets.reencrypt` into the tamper-evident audit chain (counts only — no key material, no plaintext secrets, no row IDs). Operators capturing the SOC 2 evidence pack include both events as the durable record that the rotation happened.

### Emergency rollback

If a rotation goes wrong (e.g. operator set the wrong NEW key), the previous key is still valid via `LODGE_PREVIOUS_SECRET_KEY`. To roll back:

1. Swap `LODGE_SECRET_KEY` back to the OLD value AND `LODGE_PREVIOUS_SECRET_KEY` to the (broken) NEW value.
2. Restart.
3. Run `POST /api/admin/secrets/reencrypt` — re-wraps the partial-rotated rows back to the OLD key.
4. Drop the broken key from env.

The rollback is symmetric to the forward rotation because the rotation tool only cares which key is `LODGE_SECRET_KEY` and which is `LODGE_PREVIOUS_SECRET_KEY` — they're interchangeable from the tool's perspective.

## Logs

All services log to stdout, which Docker captures:

```bash
docker compose logs -f                    # all services
docker compose logs -f api                # backend only
docker compose logs -f api --since 1h     # last hour
docker compose logs -f worker | grep ERROR
```

### Correlation IDs

Every HTTP request carries a correlation ID. On inbound requests, the API reads `X-Correlation-Id` from the request headers or mints a fresh UUID4 if none is present. It echoes the ID on the response header and stores it in a contextvar for the duration of the request.

When `LODGE_LOG_FORMAT=json` is set, every log line emitted during a request includes a `correlation_id` field. Sentry events captured during the request also carry the ID as a tag.

Grep a log aggregator for a single correlation ID to pull every log line for one request, even across multiple workers:

```bash
docker compose logs api worker --since 10m | grep '"correlation_id":"abc-123"'
```

Clients can pass their own correlation ID (useful for end-to-end traces across multiple services). The server validates the header: values longer than 128 characters or containing non-printable characters are discarded and replaced with a fresh UUID.

### JSON logging for log aggregators

Set `LODGE_LOG_FORMAT=json` to switch the API and worker to one-JSON-object-per-line output. Loki, Fluent Bit, Vector, Datadog, and friends parse this without regex.

```bash
# In .env
LODGE_LOG_FORMAT=json
```

The JSON shape:

```json
{
  "ts": "2026-04-07T22:30:01+00:00",
  "level": "INFO",
  "logger": "lodge.api",
  "msg": "Login success",
  "user_id": "abc123",
  "ip": "10.0.0.1"
}
```

Structured fields passed via `logger.info(..., extra={"user_id": "abc"})` are merged into the top level. Reserved LogRecord attributes (`pathname`, `args`, etc.) are excluded.

## Metrics, tracing, error reporting

Three optional observability surfaces, all off-or-passive by default:

### Prometheus `/metrics`

The api container exposes a `/metrics` endpoint on port 8000 with HTTP request count + latency histograms via [prometheus-fastapi-instrumentator](https://github.com/trallnag/prometheus-fastapi-instrumentator). Disabled with `LODGE_METRICS_ENABLED=false`.

The endpoint is **unauthenticated**. Keep it on a private network or put it
behind reverse-proxy authentication. The bundled stack exposes it only on the
private `lodge_metrics` Docker network; public nginx does not proxy it.

The supervised worker exposes Dramatiq metrics on its private port 9191
(or `LODGE_DRAMATIQ_PROMETHEUS_PORT` when set). Its exporter starts even when
worker actor imports exceed Dramatiq's startup wait. A missing worker target
in Prometheus is a monitoring failure even if the worker is processing jobs.

HTTP labels use FastAPI route templates such as
`/api/assets/{asset_kind}/{asset_id}/avatar`, never concrete tenant, project,
asset, or user identifiers. `http_requests_total` retains the exact
application HTTP status so authentication failures (`401`), throttling
(`429`), and server failures can be separated. Both request-duration
histograms measure time until response headers. This intentionally excludes
the lifetime of streaming responses, which may remain connected for minutes
without indicating slow request handling.

For an interactive slowdown, start with these Prometheus queries:

```promql
# Slowest normalized routes with current traffic.
topk(15,
  histogram_quantile(0.99,
    sum by (handler, method, le)
      (rate(http_request_duration_seconds_bucket[5m])))
  and on (handler, method)
  sum by (handler, method)
    (rate(http_request_duration_seconds_count[5m])) > 0.01
)

# Request fan-out and exact outcomes by normalized route.
topk(15,
  sum by (handler, method, status)
    (rate(http_requests_total[2m]))
)
```

The nginx access log retains edge-only outcomes such as client cancellation
status `499` and adds `rt` (total edge request time), `uct` (upstream
connect time), `uht` (time to upstream headers), and `urt` (complete upstream
response time). Capability-bearing paths remain redacted. Use these fields to
identify a concrete slow request, then use the normalized Prometheus route to
determine whether it is isolated or systemic.

Sample Prometheus scrape config:

```yaml
scrape_configs:
  - job_name: lodge
    metrics_path: /metrics
    dns_sd_configs:
      - names: ["api"]
        type: A
        port: 8000
```

### Table bloat and stuck snapshots

The API's `/metrics` exports the tables that look unhealthy
(`lodge_db_table_heap_bytes`, `lodge_db_table_rows{state}`,
`lodge_db_table_seconds_since_vacuum`) and the age of the oldest snapshot
vacuum must preserve (`lodge_db_oldest_snapshot_xid_age{holder}`). In
September 2026 the 32-row `usage_balances` table reached 56MB of dead versions
and its lookups became the database's most expensive statement.

- `LodgeTableBloated`: more than 8KB of heap per live row, which is dead
  space whatever the table stores. For a small table, rewrite it:
  `SET lock_timeout = '2s'; VACUUM (FULL, ANALYZE) <table>;` (retry on
  timeout). For a large one, use `pg_repack`, which does not hold an
  exclusive lock for the whole rewrite.
- `LodgeTableDeadRowsAccumulating`: autovacuum is behind. Check
  `LodgeSnapshotBlocksVacuum` first, then give the table per-table
  autovacuum settings in a migration (see 0468 and 0588).
- `LodgeSnapshotBlocksVacuum`: vacuum can remove nothing newer than the
  oldest open snapshot. Find it with
  `SELECT pid, usename, state, xact_start FROM pg_stat_activity ORDER BY age(backend_xmin) DESC NULLS LAST LIMIT 5;`
  plus `pg_replication_slots` and `pg_prepared_xacts`. A session hidden as
  `<insufficient privilege>` belongs to a role the app cannot see, such as
  the managed service's own maintenance.

### Sentry error reporting

Set `LODGE_SENTRY_DSN` to your Sentry project DSN to enable. Off by default. The container ships with `sentry-sdk[fastapi]` so no rebuild is needed.

```bash
LODGE_SENTRY_DSN=https://abc@sentry.io/12345
LODGE_SENTRY_ENVIRONMENT=production
LODGE_SENTRY_TRACES_SAMPLE_RATE=0.05  # 5% of requests sampled for performance
```

`send_default_pii=False` is enforced — Sentry receives stack traces but not request bodies or user identifiers unless you explicitly add them.

### PostHog product analytics

Lodge reports product analytics, funnel and billing events, and errors to
PostHog when `LODGE_POSTHOG_API_KEY` is set (server) and the image was built
with `VITE_POSTHOG_KEY` (browser). Both are off when blank, which is the
default for self-hosted builds. Managed production builds pin Lodge's project
key in `.github/workflows/production-release.yml`.

```bash
LODGE_POSTHOG_API_KEY=phc_...         # the project key, same as VITE_POSTHOG_KEY
LODGE_POSTHOG_HOST=https://us.i.posthog.com
LODGE_POSTHOG_ENABLED=true            # false turns server and browser off
LODGE_POSTHOG_ENVIRONMENT=production
```

What leaves the deployment:

- Server events go through one allowlist (`backend/modules/analytics/properties.py`).
  Only ids, counts, codes, durations and booleans are allowed. An event with any
  other property is dropped whole, and exception messages are redacted.
  `test_analytics_property_allowlist_contract.py` enforces this.
- The browser sends to `/ingest` on the app's own origin. nginx forwards it to
  PostHog without the session cookie, the bearer token or the client address.
  URLs lose query strings and fragments, page titles are dropped, and
  autocapture records no element text or attributes.
- Session replay is on for self-serve tenants and off for managed tenants.
  Override it per tenant with `settings_json.feature_flags.session_replay`.
  Replays mask every input, all text and all non-layout attributes. They block
  images, canvases, iframes, and data surfaces marked `ph-no-capture`
  (spreadsheets, asset pages, record lists, chat, app runs).
- Public capability routes (`/embed`, `/share`, `/a`) never load PostHog.

### Health probes

| Endpoint                            | What it checks                                | Use for                                                      |
| ----------------------------------- | --------------------------------------------- | ------------------------------------------------------------ |
| `/healthz/live`                     | Process is alive (no DB, no Redis)            | Orchestrator restart decisions (kubelet, Docker healthcheck) |
| `/healthz/ready`                    | DB and Redis are reachable                    | Load balancer membership                                     |
| `/admin/system/health` (admin only) | Aggregated DB+Redis+counters for the admin UI | Human inspection from the admin panel                        |

Both public probes return JSON; the admin endpoint returns a structured response for the System Health page.

The object-storage dependency probe performs an encrypted write/read/delete
round trip through the production wrapper stack. Its reserved probe object is
excluded from tenant quota accounting; all other objects, including other keys
under the probe's sentinel scope, remain quota controlled.

### Audit-chain integrity incidents

The System Health audit-chain count is a verified prefix, not a count of
tampered rows. For example, `796 / 70,090` means rows 1 through 796 verified and
the verifier stopped at row 797. It does not mean that 796 rows were changed.

Before treating a finding as an intrusion, preserve and classify the complete
chain from inside the API container:

```shell
python -m backend.scripts.repairs.repair_audit_chain analyze > /secure/path/audit-chain-analysis.json
```

The analyzer is read-only. It validates the signed chain-head watermark,
reports broken links separately from payload hash mismatches, and recognizes
two historical application mutations: tenant context stamped after hashing,
and a deleted user's foreign key being changed to `NULL`. A missing, unsigned,
invalid, or inconsistent watermark, any unexplained payload mismatch, or any
broken link makes the chain ineligible for automated repair.

After preserving a database backup and the analysis output, repair only a
fully classified chain with a new evidence-file path:

```shell
python -m backend.scripts.repairs.repair_audit_chain repair \
  --evidence-path /secure/path/audit-chain-repair-evidence.json
```

The repair takes the audit-chain advisory lock, refuses an existing evidence
path, writes the complete pre-repair evidence with mode `0600`, restores known
actor identity snapshots, rebuilds hashes and the signed watermark in one
transaction, appends an `audit.chain.repair` event containing the evidence
digest, and commits only after the rebuilt chain verifies. Retain the evidence
file with the incident record.

## Admin panel

The admin panel lives at `/admin` and is available to any user with `is_admin = true`. The first user to log in via OIDC (or the first user created via local auth) gets admin rights automatically.

Admin capabilities:

- **Users**: list, promote to admin, delete
- **System Config**: edit runtime-overridable settings (model selection, ingestion toggles, etc.)
- **Pipelines**: configure source connectors, view audit trails, cancel running jobs, retry failed ones
- **Tables**: browse and purge connector data
- **Backups**: create, list, upload, download, and delete database backup files
- **Audit Log**: search user-action history (logins, admin mutations, backup ops) with event-type and outcome filters, paginated with a date range picker
- **Audit Destinations**: configure HTTP webhook destinations that receive every audit event with HMAC-SHA256 signing
- **Broadcast**: post sitewide banner messages with severity, scheduled window, and target audience
- **Usage**: per-user LLM cost dashboard for the current month; highlights users near or over their quota when enforcement is on

The LLM cost dashboard, system health page, and retention policy controls are available in the admin panel.

### External audit streaming

Audit events can be forwarded to one or more external HTTP webhook destinations (SIEM, Splunk HEC, Datadog, custom handler). The admin UI at `/admin/audit-destinations` lets you add, test, enable/disable, and delete destinations.

Each destination has:

- **Name** — display label in the admin UI
- **URL** — HTTPS (or HTTP for local testing) endpoint that receives the POST
- **HMAC secret** — per-destination secret used to sign the payload (16+ characters required)
- **Enabled** — can be toggled without losing the destination config

Every audit event that lands in the `audit_log` table is also enqueued as a Dramatiq task that iterates enabled destinations and POSTs a JSON payload to each. Payload shape:

```json
{
  "id": "a0000141-0000-4000-8000-000000000141",
  "event_type": "login.success",
  "outcome": "success",
  "created_at": "2026-04-08T12:00:00+00:00",
  "actor": {
    "user_id": "uuid-or-null",
    "email": "alice@example.org"
  },
  "target": {
    "type": "user",
    "id": "uuid-or-null"
  },
  "ip_address": "10.0.0.1",
  "details": { "...": "..." }
}
```

Headers:

- `Content-Type: application/json`
- `X-Lodge-Signature: <hex>` — HMAC-SHA256 of the body using the destination's secret
- `X-Lodge-Event: <event_type>`

### Verifying the signature

The receiver should compute `hmac_sha256(secret, body_bytes)` and compare the hex digest against the `X-Lodge-Signature` header using a constant-time comparison.

Python example:

```python
import hmac
import hashlib

def verify(secret: str, body: bytes, provided_sig: str) -> bool:
    expected = hmac.new(
        secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, provided_sig)
```

curl example (Bash):

```bash
BODY=$(cat request-body.json)
SIG=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" | awk '{print $2}')
[ "$SIG" = "$PROVIDED_SIG" ] && echo OK || echo MISMATCH
```

### Delivery behavior

- **Fire-and-forget.** The audit write to the DB always happens first. Streaming is enqueued as a Dramatiq task that runs in the worker container; if the broker or a destination is down, audit events still persist in the local table.
- **10-second timeout** per destination POST.
- **Dramatiq default retries** (up to 5 with exponential backoff).
- **Last delivery status is recorded** on the destination row (`last_delivery_at`, `last_delivery_status`, `last_delivery_http_code`, `last_error`) and shown in the admin UI. Failing destinations light up red so operators notice.
- **Test button** in the admin UI sends a synthetic `event_type=test.delivery` payload synchronously so you can verify connectivity and signing before enabling real traffic.

## Broadcast messages

Operators can post sitewide banner messages from the admin UI at `/admin/broadcast`. Banners appear at the top of both the workspace and admin layouts and refresh every 60 seconds so new messages propagate quickly.

Fields:

- **Message** — plain text, 2000 character maximum. HTML and markdown are not rendered (stored literally) to avoid XSS.
- **Severity** — `info` (blue), `warning` (amber), or `critical` (red).
- **Scheduling window** — `starts_at` is inclusive, `ends_at` is exclusive. Both optional — a message with no window is active immediately and forever.
- **Dismissible** — when true, users see an X button that hides the message for the rest of their session. When false, the banner stays until its window expires or it's deleted.
- **Target audience** — `all` (including anonymous), `authenticated` (logged-in users only), or `admins` (admins only). `all` messages appear on the login page too, which is useful for announcing maintenance windows before users sign in.

The banner component sorts messages by severity (critical first) and renders each one stacked on top of the previous. Dismissals are stored in `sessionStorage` so they reset on a new browser session.

Every broadcast CRUD action writes a `broadcast.create`, `broadcast.update`, or `broadcast.delete` audit event, so the full history is queryable from the audit log.

### Audit log retention

Audit events accumulate without bound in the `audit_log` table by default — there is no automatic purge job for audit events in the current release. For a starting point, plan to prune anything older than 12 months; grant compliance frameworks like 45 CFR 164.312(b) typically require 6 years, adjust per your own regulatory scope. Run periodic manual cleanup (or schedule an external cron job) for small-to-medium deployments:

```sql
DELETE FROM audit_log WHERE created_at < now() - interval '12 months';
```

## LLM cost metering and quotas

Managed external-provider calls use the separate `usage_events` ledger.
Geocoding records one `external_provider_requests` unit for each unique cache
miss submitted to the provider, with provider and operation in event details.
Azure Maps batch requests combine up to 100 query items per HTTP call, but the
meter follows submitted query items because that is the provider transaction
unit. Geocode results are cached deployment-wide by provider contract and a
hash of the normalized query; no raw query is stored. Cache hits create no
provider-request usage. The ledger attributes a miss to the tenant and project
that caused it; Azure billing remains authoritative for invoice USD.

Every research-agent LLM call is recorded in the `token_usage` table with its prompt tokens, completion tokens, provider/model, and computed USD cost (derived from the model's `input_price_per_1m` / `output_price_per_1m` in the registry at call time). Admins view per-user totals at `/admin/usage`.

### Quota enforcement

Set `LODGE_MAX_MONTHLY_COST_USD_PER_USER` to an amount in USD to enforce a per-user monthly cap. `0.0` (the default) disables enforcement but still tracks cost for reporting.

```bash
# In .env — cap each user at $100 / month of LLM spend
LODGE_MAX_MONTHLY_COST_USD_PER_USER=100
```

When a user exceeds their cap, the research stream endpoint returns HTTP 429 with a message indicating the overage. The user can still see their usage in their own dashboard; only new calls are blocked.

**What is metered today:**

- Research agent LLM calls via `backend/api/research.py` → `AgentLoop` → OpenAI-compatible completion endpoint

**Not metered by the current usage ledger:**

- Ontology resolution agent (`backend/core/ontology/agents/document_resolution.py`)
- Dedup agent (`backend/core/ontology/dedup_agent.py`)
- Embedding calls from the ingestion pipeline
- Title generation calls

These run with the admin's credentials and are typically much cheaper than research agent calls. Treat their provider bills as external cost evidence unless a deployment adds explicit metering for them.

**Storage growth:** each LLM call writes one row. For busy deployments consider pruning rows older than your retention horizon:

```sql
DELETE FROM token_usage WHERE created_at < now() - interval '12 months';
```

## Soft delete and data retention

Document deletions are **soft** by default. When a user calls `DELETE /documents/{id}` the row is marked with a `deleted_at` timestamp and stays queryable via `GET /documents?include_deleted=true` or `GET /documents?deleted_only=true`. Within the retention window the user can restore the document with `POST /documents/{id}/restore`.

After the retention window expires, the `retention_purge_daily` scheduled task hard-deletes expired rows automatically (default cron `0 4 * * *` UTC; toggle with `LODGE_SCHEDULED_RETENTION_ENABLED`). Admins can also trigger an immediate purge via `POST /admin/retention/purge`.

Configure the retention window via `LODGE_RETENTION_DAYS` (default: 30 days).

```bash
# In .env
LODGE_RETENTION_DAYS=30
```

The purge:

1. Finds documents whose `deleted_at` is older than `now() - retention_days`
2. Hard-deletes their `document_chunks` rows
3. Hard-deletes the document rows themselves
4. Records a `retention.purge` event in the audit log with counts

Vector embeddings in pgvector referenced by deleted chunks are outside the document purge path. A small amount of orphaned vector storage can accumulate after each purge. The chunks are unreachable from document reads, but operators should monitor vector-table growth in retention-heavy deployments.

Compliance note: soft delete gives users a real safety net for accidental deletion, but it also means "deleted" data remains queryable by admins for up to `retention_days`. If your policy requires immediate hard delete on user request (e.g. GDPR right-to-erasure), either set `LODGE_RETENTION_DAYS=0` and run the purge immediately, or use the database CLI for an immediate row delete.

## Troubleshooting

### The API container is unhealthy

```bash
docker compose logs api --tail 100
```

Common causes:

- **Migration failure**: the DB is in a bad state, usually from an interrupted upgrade. Check the traceback for the Alembic revision that failed; restore from backup if needed.
- **Missing LODGE_SECRET_KEY**: the API won't start without a secret key. Check `.env` is mounted correctly.
- **Can't connect to Postgres**: the `db` service isn't healthy. Check `docker compose logs db` — usually a permissions or disk-space issue.

### Workers aren't processing jobs

```bash
docker compose logs worker --tail 100
docker compose exec redis redis-cli LLEN dramatiq:default
```

A growing queue with idle workers usually means:

- Worker container crashed (check `restart: unless-stopped` is honoring the restart)
- Database contention (long-running transactions blocking workers)
- LLM provider rate-limited (check for 429 errors in the log)

### OIDC login loops or fails

- Check that `LODGE_OIDC_REDIRECT_URI` exactly matches the authorized redirect URI registered with your IdP (trailing slash matters)
- `LODGE_COOKIE_SECURE=true` requires HTTPS — you'll get cookie-not-set loops on plain HTTP
- OIDC discovery failures usually mean `LODGE_OIDC_PROVIDER_URL` is wrong. It should be the issuer URL, not the authorization endpoint.

### Ingestion is slow

- Check the embedding batch size (`LODGE_EMBEDDING_BATCH_SIZE`, default 10). Larger batches are cheaper per-document but hit rate limits faster.
- Check the worker process/thread count (`--processes 2 --threads 4` in `docker-compose.yml`). Scaling workers horizontally is fine.
- OpenAI embedding rate limits are the common bottleneck — monitor provider usage dashboards.

### Agent file delivery reports permission denied

Local object storage writes use atomic partial files under
`/app/data/files/<project-id>`. The API and worker run as UID/GID 1000. Compose
runs the one-shot `storage-init` service before either application service and
repairs ownership on the persistent `documentdata` volume, including volumes
created by older root-running releases.

Confirm the deployed initializer completed and verify ownership without
changing content:

```bash
docker compose ps storage-init
docker compose exec -u root api find /app/data/files ! -user 1000 -print -quit
```

The second command should print nothing. Recreate the API and worker with the
current Compose definition if the initializer did not run; do not make the
volume world-writable.

### Agent shell files disappear between calls

In Compose deployments, `api`, `worker`, `agent-worker`, and `scheduler` must
all mount the `agent_sessions` volume at `/agent-sessions` with
`LODGE_AGENT_SESSION_ROOT=/agent-sessions`. `storage-init` grants the volume
root to UID/GID 1000 without recursively walking session contents on every
deploy. Check the effective topology and ownership without changing data:

```bash
docker compose config | grep -A4 LODGE_AGENT_SESSION_ROOT
docker compose exec -u root api find /agent-sessions -maxdepth 1 ! -user 1000 -print -quit
```

Do not mount `agent_sessions` into `sandbox-runner`. The runner receives a
single copied job directory through `/sandbox-jobs`; mounting the durable root
would expose other conversations to authored code.

### SQL and workbook reads by agents

Every SQL or workbook read an agent makes runs in a process of its own, with a
deadline, a memory ceiling and its own database session. Loading the application
into that process takes 10 seconds or more, so each API replica and worker that
runs agents keeps one process with it loaded and copies it for each read. It
starts with the first agent turn, holds about 600 MB, and leaves after ten idle
minutes. A read that cannot use it loads the application itself, as before. Set
`LODGE_AGENT_READER_HOST=false` to save the memory and accept the slower reads.

The API uses about 0.9 GB when it starts and 1.8 GB after a few agent builds,
before this process. Above 80% of its limit it refuses requests with 503 when
more than two are in flight, so `docker-compose.core.yml` allows it 4 GB. Set
`LODGE_API_MEM_LIMIT` to change that. `docker-compose.yml` runs several replicas
at 2 GB each, so it leaves the loaded process off for the API.

### Disk filling up

- Embedded documents are stored in Postgres (pgvector) — check `pg_size_pretty(pg_database_size('lodge'))`.
- Uploaded file bytes live under `/app/data` inside the api container, which is a Docker volume.
- Redis appendonly log can grow if you have a high write rate; `redis-cli BGREWRITEAOF` compacts it.
- Docker logs. Services in both Compose files rotate their logs. Containers you
  create outside Compose use the Docker daemon's default, which does not rotate;
  set `log-driver` and `log-opts` in `/etc/docker/daemon.json`. A logging change
  applies only when the container is recreated;
  `docker inspect -f '{{.HostConfig.LogConfig}}' <name>` shows what a container
  uses now. To free space at once, `truncate -s 0` the file from
  `docker inspect -f '{{.LogPath}}' <name>`. That discards the log.

### Redis broker memory exhausted

The self-hosted broker uses AOF persistence and `noeviction`, matching the
managed Azure broker's eviction policy. Its default data-memory limit is
256 MiB. At that limit, Redis refuses memory-growing writes instead of
evicting queued jobs, leases, or coordination keys. Existing reads and
capacity-releasing operations remain available.

Inspect `INFO memory`, `INFO stats`, queue growth, and Redis write errors.
Restore consumer throughput or provision sufficient broker capacity before
retrying refused submissions. Do not switch the broker to a cache eviction
policy or flush it to recover capacity: both can discard accepted work.

## Getting help

- Bug reports → GitHub Issues on this repository (or your support channel for
  managed deployments)
- Security reports → see `SECURITY.md` in this repository for the full
  coordinated disclosure policy
- Operator questions → GitHub Discussions on this repository (or your managed
  support channel)

## Time-series materialization completeness

A time-series materialization is complete only after every published property
reference has a current cache row. A verified empty source result is stored as
an empty series; a missing source column or incomplete write fails the run.
`execution_options.time_series_cache_completion` records the source transaction,
mapping fingerprint, checked references, reused rows, new rows, and verification
time. Source or mapping changes invalidate this proof. The completeness and
freshness endpoints report an unverified historical run as needing repair.

When the source table commits a newer transaction while a run is materializing
(a live feed that updates faster than a run finishes), the run still completes
for its pinned snapshot but records
`execution_options.time_series_cache_superseded` (the newer transaction)
instead of the proof: fast reads serve only the live transaction's cache rows,
so no proof is possible for the older snapshot. Freshness then reports the
mapping stale and queues an ordinary run for the newer transaction, which
certifies the cache. Before this, every such run failed with "Time-series cache
input changed during materialization" and kept none of its outputs.

The normal freshness refresh queues a cache-only materialization when the
original entity outputs are complete and their inputs have not changed. This
uses the existing worker progress, lease, cancellation, and recovery controls.
It retains the original entity and relationship writes and resumes committed
cache pages. Cache-only work does not request another graph refresh. Changed
inputs require ordinary materialization.

For an operator backfill, use `python -m backend.scripts.backfills.backfill_timeseries_cache`
with `--project-id`, `--tenant-id`, `--branch-id`, and optionally `--mapping-id`.
The command commits bounded pages, reuses current rows after interruption, and
records completion proof for an unchanged successful materialization. Keep the
source tables and reference ledgers intact during repair.


## Repairing existing mapping outputs

Open an active mapping and choose **Repair existing outputs**. Preview the
selected repair, then apply it. The panel shows durable progress and supports
cancellation. Interrupted date repairs expose **Resume repair** and **Restore
previous dates**; summary repairs offer **Restore previous summaries**.
Retrying a fast-read repair reuses the cache pages already
committed. Repairs use the normal materialization worker and lease controls.
An explicit fast-read repair queues a new cache-only run even when an earlier
run recorded complete coverage: cache rows may have gone missing since that
verification. Repeated requests while a repair is active reuse that active run.

**Remove unsupported relationship dates** clears the selected relationships'
validity bounds and marks their dates as unknown on future runs. Use it when a
source record's update date was mistakenly used as a relationship date. It
preserves entity and relationship IDs, properties, evidence, source rows, and
resolution decisions. Each changed bundle retains its previous dates for
restoration. Mapping configuration changes only after all pages finish; a
cancelled repair retains its audit and committed progress. Restoration refuses
to overwrite subsequent mapping or relationship changes.

**Change profile summaries** chooses each numeric property's function separately:
Average, Sum, Minimum, Maximum, Count, First value, or Latest value. For example,
a per-game participation flag can use Sum while assists remain an Average.
Only changed properties are recomputed, using their complete cached observations.
Original and resolved profiles, typed property indexes, and profile views are
updated together. Recorded observations, relationship dates, source evidence,
and resolution memberships are retained. Profile corrections remain authoritative.

Summary repairs require a completed mapping with unchanged inputs and current,
published time-series references and cached history. They check the current
summary against those observations before writing and fail visibly on missing
history or an unexplained difference. Progress and previous values are saved in
bounded transactions; resume continues from committed work and restoration
refuses to overwrite a later correction. A changed resolution revision also
stops the repair so it cannot mix different sets of resolved profiles.

This path requires unchanged source inputs and a completed mapping whose
relationships use bundled storage. The preview expires when configuration,
source, or outputs change. Older relationship storage and changes to identity,
source columns, or property input definitions still require materialization.
Date and summary repairs refresh the graph through the ordinary completion dependency. Fast-read
repairs rebuild missing cache entries without rewriting entities or requesting
another graph refresh.

The API uses `POST /ontology/tabular/mappings/{mapping_id}/repair-preview` and
`POST /ontology/tabular/mappings/{mapping_id}/repair-runs`. Both require ontology
management authority and access to the mapping's project and exact branch.
Apply requests carry the preview token; resume and restore requests name the
latest repair run. Existing materialization status and cancellation endpoints
remain the control surface. Summary requests use `kind: "summaries"` and a
`summaries` object mapping property names to functions, such as `{"gp":"sum"}`.
Successful date and summary repairs amend the same mapping
version and record the complete before/after configuration in the repair run.


### Resolution passes and matching constraints

In the Data Map, Duplicates → Runs shows the current pass and completed
pass counts: candidates, review decisions, records kept separate, distinct related
records, and applied merges. The current candidate count can increase while the
worker discovers additional pairs; it is not a fixed final total.

Source refreshes that add or change entities start resolution runs on their
own (`docs/architecture/entity-resolution-runtime.md`). A refresh that lands while a run is
working queues one pending follow-up, shown as "Waiting for the current run"
when nothing else is working; Cancel stops it before it starts.

Resolution → Decisions displays a page of results independently of the review
count and provides Previous/Next navigation. Failed refreshes retain the last
loaded page and show an error. The same toolbar can start a new resolution run
without leaving the decision queue.

Resolution → Setup → Never merge rules shows hard constraints separately from
scoring evidence. Edit setup allows conflicting-property rules, required values,
and equivalent-value aliases to be edited. Conflicting normalized values block
merges regardless of score; required fields also block pairs with missing values.
Saving setup preserves the existing scoring thresholds and creates the normal
versioned contract; an already running job retains its submitted contract.

### Asset info and content views

Spreadsheet workspaces fit unsized columns to their content on load. Long values wrap with taller rows; imported and manually saved column widths and row heights remain authoritative. Embedded lineage maps use viewport-relative heights so the graph remains readable in both full pages and split panes.

Table info shows row and column counts, source details, lineage, operations,
and versions. Open in spreadsheet opens the rows and schema; info does not load
an inline row preview or column list. Ontology mapping and schema history load
when their sections are opened.

Document info retains the original PDF embed when the file is available.
Extracted text opens through the editor; citation locations and paragraph picking
open a separate text reader. Consent and version history remain compact sections
on the info page.

### Choosing notification activity

Open **User menu → Notification settings**. The **Across all projects** topic
checkboxes control in-app, email, and Slack notifications for every current and
future project, including automatic subscriptions for system administrators.
Uncheck **Ontology** to mute all ontology activity. Expand a topic's **Individual
notifications** only when you want to mute specific events instead. Click **Save
notification settings** and wait for **Saved**. Failed saves retain your changes
and show an error so you can retry; a reload shows the last saved settings.

Project subscriptions appear below the account-wide controls. Click **Edit** on
any existing row to change its activity in place, or expand **Add project
subscription** to create one. **Receive only** limits received activity; no
selection receives all activity. **Mute** excludes topics or individual events.
Account-wide mutes take precedence over every project subscription. Administrators
can edit another user's project subscriptions with the same inline controls.

`GET /api/notifications/subscriptions/event-types` returns the authenticated static
activity catalog from the domain-event registry. Create and patch subscriptions
with `verb_patterns.include` and `verb_patterns.exclude` arrays. Exclusions take
precedence. Existing custom patterns are retained by the editor. Account settings
use `GET` and `PATCH /api/users/me/notification-preferences`; partial updates
preserve omitted settings. Muting hides existing inbox items and badge counts and
blocks queued email/Slack delivery without deleting notification history.

### Notification scope and background activity

The notification badge counts unread deliveries, not running jobs. Automatic
ontology subscriptions deliver contract blockers, resolution/review blockers,
relationship blockers, approval requests, and operation failures. The former
`include: ["ontology.*"]` default is interpreted as that same actionable
set even when exclusions or metadata are present; an exact verb subscription can still opt into materialization successes.
Automatic subscription setup preserves existing custom filters and paused state.
An unchanged ontology status fingerprint is not reissued every scheduler interval;
a different fingerprint, or recurrence after a successful projection, creates a
new alert. Full run evidence remains in the
projection history.

Opening the inbox checks recent deliveries in batches until its visible page is
full. Unread counts and mark-read actions authorize only their candidate rows,
so previously read history does not add permission work to those operations.
The panel retains its last page while refreshing on reopen. Read actions update
immediately, restore the previous state on failure, and reconcile against the
server in the background. A subsequent write cancels stale refreshes. Notifications arriving after the displayed snapshot
remain unread.

Subscriptions express interest and grant no access. Delivery and inbox reads
recheck the active recipient's current tenant, project capabilities (including
group and custom roles), project policies, asset audience, mandatory markings,
and ontology subject scope. Notifications contain stored event content, so
project content-read authority is required. Approval requests additionally require
approval authority; ontology configuration blockers require schema-write authority.
Revoked rows remain stored for audit but disappear from inbox pages and unread
counts. Queued email and Slack deliveries apply the same current-access check.
Project-scoped credentials cannot use the inbox to read outside their allowlist.
