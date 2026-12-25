# Scheduled tasks

The Scheduled Tasks page shows the worker-backed recurring jobs that
Lodge runs automatically. Operators can inspect the effective cadence,
pause individual jobs, run a job immediately, cancel queued/running
work, and watch persisted progress.

## Built-in tasks

| Task | Default schedule | What it does |
|---|---|---|
| `backup_daily` | `0 3 * * 0` (03:00 UTC Sunday) | Runs `pg_dump` into the configured snapshot store |
| `backup_verify_daily` | `0 5 * * *` (05:00 UTC) | Probes recent backup files with `pg_restore --list` to confirm they restore cleanly |
| `retention_purge_daily` | `0 4 * * *` (04:00 UTC) | Hard-deletes soft-deleted documents older than the retention window |
| `dr_alerts_dispatch` | every 15 min | Walks DR alert rules and dispatches stale-backup / archiver-failure / replication / drill-failure alerts |
| `synthetic_probes_dispatch` | every 5 min | Runs every registered synthetic probe (DB connectivity, object storage health, realtime reachability) |
| `audit_chain_verify` | hourly | Walks the audit log and verifies every row's hash chain; surfaces tamper / truncation findings |
| `tenant_exports_dispatch` | every 15 min | Walks per-tenant export schedules, fires due ones, applies retention windows |
| `llm_models_sync_daily` | `0 5 * * *` (daily 05:00 UTC) | Lists each configured provider's models, merges public pricing, adds new models and disables ones no longer offered |
| `health_compute_6h` | every 6 hours | Computes per-asset health metrics (size, edge counts, lineage status) across every project |
| `quality_eval_3h` | every 3 hours | Iterates enabled `data_quality_rules` and persists run outcomes |
| `transform_dispatch_5m` | every 5 min | Dispatches transforms whose `schedule_cron` is due or whose declared inputs materialized after their last run. A transform whose last editor can no longer edit it has its schedule turned off instead, recorded in the audit log as `transform.schedule.stopped`; anyone who can edit it can turn the schedule on again |
| `managed_pipeline_dispatch_1m` | every 1 min | Advances active managed-pipeline runs and dispatches due interval/cron triggers for governed connector + transform DAGs |
| `managed_pipeline_writebacks_1m` | every 1 min | Dispatches approved managed-pipeline outbound writebacks with the same durable retry posture as webhook delivery |
| `operational_rules_2m` | every 2 min | Wakes operational rules: events since the durable watermark, objects dwelling past a threshold, schedules whose bucket is due |
| `engineering_verification_refresh_5m` | every 5 min | Rechecks bounded due engineering-verification packages in Main and every active branch, persists the exact current invalidation basis, and emits one review event per changed stale fingerprint |
| `reply_correlation_5m` | every 5 min | Joins inbound Gmail threads back to the operational objects whose send started them, so `awaiting_reply` can advance |
| `custom_domain_recheck_daily` | daily 04:17 | Re-checks each verified tenant custom domain's `_lodge-verify` TXT record; a record missing on two consecutive checks unverifies the domain (DNS timeouts never do) |
| `notifications_dispatch_2m` | every 2 min | Sweeps recent `domain_events` and materializes notification rows for matching subscriptions |
| `email_digest_1h` | hourly | Emits per-user digest emails when each user's cadence interval (daily or weekly) has elapsed |
| `search_index_2m` | every 2 min | Sweeps recent `domain_events` and upserts OpenSearch docs for every distinct asset touched |
| `workspace_index_2m` | every 2 min | Sweeps document_workspace events and re-embeds workspace contents |
| `pending_embedding_2m` | every 2 min | Queues search indexing for documents uploaded while their organization had no search model, once it has one. A document whose indexing run failed is left for the pending-embedding backfill (`POST /api/admin/assets/documents/pending-embedding/backfill`); that backfill also re-queues documents marked `skipped_permanent` with `no_chunks` whose original is still stored |
| `effective_membership_certification_10m` | every 10 min | Queues a worker job that persists the effective membership set of each active graph revision missing one, so entity reads stop rebuilding it per request. Reads of such a revision also queue the job once |
| `slack_dispatch_2m` | every 2 min | Sends pending `delivery=slack` notifications as direct messages from each project's Slack connection |
| `self_serve_recovery_1m` | every 1 min | Grants the included monthly AI credit to new Free and Growth trial organizations whose grant was refused at signup, up to 50 at a time. System administrators receive a notification when a grant keeps failing. |
| `self_serve_welcome_email_1m` | every 1 min | Emails each new self-serve organization's administrator a welcome with the link to their workspace (and, on a Growth trial, that the trial is on). Retries until the email provider accepts it. |
| `organization_data_export_ready_email_1m` | every 1 min | Emails the administrator who requested an organization data export once it is ready, with a link to the export section of Billing & Usage. Retries until the email provider accepts it. When the organization has no email sender or public address configured, the export page says no email was sent. |
| `organization_data_export_expiry_15m` | every 15 min | Deletes organization data export archives whose seven-day download window has closed, and any upload left behind by an export that failed or was cancelled. |
| `self_serve_starting_use_case_1m` | every 1 min | Copies the starting use case chosen at signup (its definition, the data a person put into it and frozen copies of the tables its connectors filled, but not what its pipelines produce or the connectors themselves) into the new organization and runs its pipelines that need no AI once. Their schedules start paused. |
| `self_serve_use_case_ai_runs_5m` | every 5 min | Runs a copied use case's AI pipelines once, after the organization connects both its chat and embedding models on the AI settings page. |
| `organization_purge_1m` | every 1 min | Finishes deleting each organization its own administrator deleted from Billing & Usage: removes its stored files, Iceberg and per-table PostgreSQL tables, then every row it owns. Up to 20 organizations a run; one that fails is logged and retried on the next run. The audit log and Growth trial records are kept. |
| `growth_trial_expiry_daily` | daily 00:25 | Moves every 14-day Growth trial that ended without an upgrade to the Free plan. Its data stays. Projects and people past Free's limits stay too, but adding new ones is refused until the organization upgrades. |
| `webhook_dispatch_2m` | every 2 min | Sweeps recent `domain_events`, matches webhook subscriptions, POSTs HMAC-signed payloads |
| `text_mention_linking_5m` | every 5 min | Links source entities to the target entities their text names, for every enabled `text_mention` relationship type (one bounded, idempotent pass per project) |
| `spatial_proximity_linking_5m` | every 5 min | Links source entities to the target entities within the type's radius, for every enabled `spatial_proximity` relationship type (one bounded, idempotent pass per project; needs PostGIS) |
| `brief_scoring_1h` | hourly (:20) | Appends each briefed entity's named-parts score as a `brief_score` observation, one per entity per hour bucket, for every type whose summary card declares a brief |
| `materialization_freshness_15m` | every 15 min | Queues a durable materialization run for eligible active tabular mappings whose DataTable has a transaction newer than its last run, per project, in dependency order, a bounded slice per tick; model prediction mappings require an explicit run and are excluded; compatible schema drift is re-pinned first; a mapping whose last run failed on the same source waits 15 min, then 30, 60 … up to a day before it is retried; a mapping a live pipeline applies window by window (its read cursor moved in the last hour) is reported as live and skipped |
| `storage_metering_30m` | every 6 hours | Samples object-storage usage and writes a `storage_bytes` gauge event |
| `database_metering_30m` | every 30 min | Samples PostgreSQL physical usage and writes deployment and tenant-attributed `database_bytes` gauges |
| `active_users_metering_1h` | hourly | Counts distinct active users per tenant; writes one `active_users` gauge event per tenant |
| `azure_worker_slot_recovery_1m` | every 1 min | Checks one Azure worker execution and releases up to 32 of its slots only after it stops; unmeasured usage stays reserved |
| `vm_worker_slot_recovery_1m` | every 1 min | Checks one VM worker ownership lock and releases up to 32 of its slots only after its process tree exits; unmeasured usage stays reserved |
| `retention_policies_6h` | every 6 hours | Applies enabled `RetentionPolicy` rules: archives rows of declared `asset_kind` past `archive_after_days` |
| `saved_search_alerts_5m` | every 5 min | Replays each alert-enabled saved search; fires in-app notifications + DomainEvents on new matches |
| `asset_graph_sensors_2m` | every 2 min | Bridges `DomainEvent` stream to asset-graph runtime; matches verbs against registered `@sensors` and dispatches triggered assets |

## Columns

| Column | Description |
|---|---|
| Task | Task identifier + description |
| Cadence | Effective cron expression or paused state |
| Last run | When the task last ran |
| Status | `queued`, `running`, `cancelling`, `cancelled`, `success`, `failed`, or `--` (never run), with progress and failure text when available |
| Duration | How long the last run took |
| Next run | When the scheduler will next fire this task |
| Actions | Run, cancel active work, or edit state/cadence |

## Running a task manually

Click **Run now** on any enabled task row. The API records a queued
state and enqueues worker-backed work, so long tasks do not occupy an
API worker thread or freeze the admin page. The next scheduled run is
computed from the effective cadence and remains visible in the row.

Use this to test a task after configuration changes (e.g. after
changing the retention window) or to force an immediate backup.

If a task is queued, running, or cancelling, the row exposes
**Cancel** instead of **Run now**. Cancellation is cooperative: queued
tasks are marked cancelled immediately, while running tasks stop at the
next safe checkpoint and preserve the latest progress message.

## Tuning schedules

Open a task's settings action to change its enabled state or cron
cadence. Overrides are persisted and take effect without a restart.
Saving the default enabled state or default cron clears the override
and returns the task to its shipped configuration.

## Disabling tasks

Pause a single task from the Scheduled Tasks page; the override
applies without a restart. Deployment defaults (the shipped cadence
and enabled state each task starts with) are managed by the platform
operator.

## When a task fails

Failed tasks show a red `failed` badge in the Status column. The
scheduler does NOT retry automatically — the next run fires on
schedule as normal. The row's failure text carries the error.

Common failure causes:
- **backup_daily fails**: backup storage is full. Free space by
  deleting old backups from the Backups page.
- **retention_purge_daily fails**: the database was briefly
  unavailable. It will retry on its next scheduled run.
- **llm_models_sync_daily fails**: a provider's model list or the
  public pricing catalogs could not be read. Every other provider
  is still synced and nothing is disabled for the provider that
  failed. Admin > Models shows which source failed and why; an
  expired provider key or Codex login is the usual cause.
