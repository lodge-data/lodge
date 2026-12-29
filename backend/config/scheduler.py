from pydantic import BaseModel


class SchedulerSettings(BaseModel):
    # Scheduled tasks (backend/workers/scheduler.py periodic task registry).
    # Cron fields can be overridden via env vars; invalid expressions fall
    # back to the defaults listed here.
    scheduled_tasks_enabled: bool = True
    scheduled_backup_enabled: bool = True
    # Weekly: each dump reads the whole database through the private
    # endpoint. The managed server's point-in-time restore covers the days
    # between dumps.
    scheduled_backup_cron: str = "0 3 * * 0"  # 03:00 UTC Sunday
    scheduled_backup_verify_enabled: bool = True
    scheduled_backup_verify_cron: str = "0 5 * * *"  # 05:00 UTC daily, after backup + retention
    backup_verify_count: int = 3  # how many recent dumps to probe per tick
    scheduled_retention_enabled: bool = True
    scheduled_retention_cron: str = "0 4 * * *"  # 04:00 UTC daily
    # Ontology history purge: projection runs, domain events, resolved raw
    # observations, orphaned asset-graph executions, and terminal extraction
    # batches past their retention windows (the *_retention_days platform
    # settings; 0 disables a table's purge). Offset 45 minutes from the
    # document retention purge so the two hard-delete sweeps don't contend.
    scheduled_ontology_history_purge_enabled: bool = True
    scheduled_ontology_history_purge_cron: str = "45 4 * * *"  # 04:45 UTC daily
    # DR alert dispatcher tick. Walks the four DR rules
    # (stale base backup, recent archiver failure, replication
    # gate failed, recent drill failed) and dispatches alerts
    # via the existing alerting service. The dispatcher itself
    # is rate-limited by alerting's fingerprint dedup, so the
    # tick can run frequently without paging on-call repeatedly
    # for a stuck-failing condition.
    scheduled_dr_alerts_enabled: bool = True
    scheduled_dr_alerts_cron: str = "*/15 * * * *"
    # Hours since the last successful WAL-G base backup before
    # the dr.stale_backup rule fires. 36h covers a daily
    # schedule that missed one fire (24h cadence + 12h slack).
    dr_stale_backup_threshold_hours: int = 36
    # Window over which a recent pg_stat_archiver failure
    # triggers the dr.archiver_failure rule. Catches a real
    # outage without over-firing on a single transient failure
    # that already recovered.
    dr_archiver_failure_window_hours: int = 1
    # Synthetic probe dispatcher tick. Each tick walks
    # the registered probes (DB connectivity, object storage
    # health, realtime reachability — operators add more) and
    # records pass/fail in synthetic_probe_results. Failures
    # fan into the existing alerting service with a stable
    # per-probe fingerprint so on-call pages once per
    # incident.
    scheduled_synthetic_probes_enabled: bool = True
    scheduled_synthetic_probes_cron: str = "*/5 * * * *"
    # URL for the realtime healthz probe. Empty disables the
    # probe — useful when realtime is intentionally not
    # deployed (e.g. headless API tier).
    realtime_url: str = ""
    # Audit-chain verification tick. Walks the full audit log + recomputes
    # hashes every 6 hours (4 full SOC2/HIPAA proofs/day without hammering
    # the DB every hour); /admin/audit-chain/verifications supports on-demand runs.
    scheduled_audit_chain_verify_enabled: bool = True
    scheduled_audit_chain_verify_cron: str = "0 */6 * * *"
    # DLP scan hooks. Run a regex pass over outgoing
    # exports + publications and emit `dlp.scan` audit events with
    # finding counts (never matched text). Default ON — there's
    # essentially no cost for clean payloads, and the audit row
    # gives operators visibility into what their data carries.
    dlp_scan_enabled: bool = True
    # When True, a scan with findings raises a typed error mapped
    # to HTTP 409 by the calling endpoint. Default OFF (warn mode)
    # so research deployments with explicit IRB de-id workflows
    # aren't blocked by their own intentionally-PHI-bearing exports.
    # Deployments handling raw EHR exports should flip this on.
    dlp_block_on_findings: bool = False
    # Per-asset-kind RetentionPolicy auto-archive.
    # Default OFF — operators opt in once they've reviewed the
    # first policy's preview + confirmed the cutoff is sane.
    scheduled_retention_policies_enabled: bool = False
    # 6-hourly at :15 to avoid colliding with health_compute
    # (runs on the hour).
    scheduled_retention_policies_cron: str = "15 */6 * * *"
    scheduled_llm_refresh_enabled: bool = True
    scheduled_llm_refresh_cron: str = "0 */6 * * *"  # every 6 hours UTC
    scheduled_health_compute_enabled: bool = True
    # Every 6 hours — catches new assets + lineage changes without
    # flooding the log. Handlers must stay idempotent.
    scheduled_health_compute_cron: str = "0 */6 * * *"
    scheduled_quality_eval_enabled: bool = True
    # Every 3 hours offset by 30min so it doesn't collide with the
    # top-of-hour health compute tick. Evaluator is append-only so
    # repeat runs just grow history; 3h balances drift-catch speed
    # against log volume.
    scheduled_quality_eval_cron: str = "30 */3 * * *"
    # Property-facet cache sweep: dispatches a refresh for any project
    # left dirty (property-index or merge writes, or a refresh the
    # previous tick could not finish). Offset 10min so it does not
    # collide with quality_eval or health_compute.
    scheduled_property_facet_summary_enabled: bool = True
    scheduled_property_facet_summary_cron: str = "10 */3 * * *"
    # Transform scheduler. Every 5 minutes is loose
    # enough to keep the scheduler unburdened but tight enough
    # that auto-rerun-on-upstream feels responsive (within 5min
    # of an upstream materializing). Operators tune via
    # LODGE_SCHEDULED_TRANSFORM_DISPATCH_CRON; per-transform
    # cron expressions still apply within each tick.
    scheduled_transform_dispatch_enabled: bool = True
    scheduled_transform_dispatch_cron: str = "*/5 * * * *"
    # Managed pipelines are the governed orchestration layer over
    # connector syncs, transforms, ontology materialization, and later
    # entity resolution. The dispatcher is cheap when no active managed
    # pipelines exist, and a one-minute tick matches connector schedule
    # resolution without making custom cadences feel laggy.
    scheduled_managed_pipeline_dispatch_enabled: bool = True
    scheduled_managed_pipeline_dispatch_cron: str = "*/1 * * * *"
    # Live stream pipelines can be heavy: each active run may hold open
    # connector resources, commit DataTable transactions, and wake downstream
    # consumers. Keep dev/prod safe by default; operators can raise these
    # once shared producers and stronger backpressure are available.
    managed_pipeline_stream_max_active_global: int = 8
    managed_pipeline_stream_max_active_per_project: int = 4
    scheduled_notifications_dispatch_enabled: bool = True
    scheduled_operational_rules_enabled: bool = True
    scheduled_operational_rules_cron: str | None = None
    scheduled_engineering_verification_refresh_enabled: bool = True
    scheduled_engineering_verification_refresh_cron: str | None = None
    scheduled_engineering_verification_refresh_interval_seconds: int = 900
    scheduled_engineering_verification_refresh_max_runs_per_scope: int = 100
    scheduled_reply_correlation_enabled: bool = True
    scheduled_reply_correlation_cron: str | None = None
    # Daily. Re-checks every verified tenant custom domain's DNS TXT record.
    scheduled_custom_domain_recheck_enabled: bool = True
    scheduled_custom_domain_recheck_cron: str | None = None
    # Every 2 minutes. Dispatcher is an idempotent sweep reading
    # recent DomainEvents + upserting into notifications; the cadence
    # drives in-app perceptual latency (how long after the event
    # fires does the inbox light up). 2 minutes is loose enough to
    # keep the scheduler unburdened but tight enough that users
    # don't feel the lag; individual site operators can tighten via
    # LODGE_SCHEDULED_NOTIFICATIONS_DISPATCH_CRON.
    scheduled_notifications_dispatch_cron: str = "*/2 * * * *"
    # Self-serve follow-ups after the Stripe Checkout webhook provisions an
    # organization: the welcome email with the password-setup link, and the
    # starting use case copy. Sweeps, so a provider outage is retried.
    scheduled_self_serve_followups_enabled: bool = True
    # Queue documents that waited for a search model once their organization
    # has one (a model connected after the upload).
    scheduled_pending_embedding_enabled: bool = True
    scheduled_pending_embedding_cron: str = "*/2 * * * *"
    scheduled_slack_dispatch_enabled: bool = True
    # Same 2-minute cadence as the event → notification dispatcher;
    # a single event → notification row → Slack message completes
    # within ~4 minutes end-to-end. Operators can tighten via
    # LODGE_SCHEDULED_SLACK_DISPATCH_CRON when they care about
    # tighter push-style latency.
    scheduled_slack_dispatch_cron: str = "*/2 * * * *"
    # Outbound webhook dispatcher. Same 2-minute cadence
    # as the other DomainEvent-driven dispatchers; idempotent via
    # the (subscription_id, event_id) unique constraint so overlap
    # between ticks is safe.
    scheduled_webhook_dispatch_enabled: bool = True
    scheduled_webhook_dispatch_cron: str = "*/2 * * * *"
    scheduled_email_digest_enabled: bool = True
    # Hourly tick — the digest worker iterates opted-in users and
    # only sends when each user's cadence interval has elapsed.
    # An hourly tick for "daily" users lands within roughly an
    # hour of same-time-yesterday, which matches user expectations
    # for a digest cadence.
    scheduled_email_digest_cron: str = "15 * * * *"

    # Saved-search alerts. Default-on but per-row opt-in
    # via SavedSearch.alert_enabled, so this enables ZERO work
    # until users actually flip alerts on. 5-minute cadence keeps
    # OpenSearch query volume bounded — saved-search alerts are
    # "you have new matches" notifications, not realtime: 5 min
    # latency to first alert is well under the SaaS norm and the
    # OpenSearch cost is N enabled searches per tick.
    scheduled_saved_search_alerts_enabled: bool = True
    scheduled_saved_search_alerts_cron: str = "*/5 * * * *"

    # Asset-graph sensor → runtime dispatcher. Reads recent DomainEvents, matches against registered
    # @sensors, dispatches the triggered assets via run_plan(). 2-min
    # cadence matches the notification dispatcher; the task no-ops
    # cheaply when no @assets are registered, so leaving this enabled
    # while pipelines migrate one-by-one is safe.
    scheduled_asset_graph_sensors_enabled: bool = True
    scheduled_asset_graph_sensors_cron: str = "*/2 * * * *"
    scheduled_asset_graph_sensors_running_timeout_seconds: int = 300

    # SMTP for the email digest worker. Empty ``smtp_host`` switches
    # the default sender to a log-only no-op so the scheduled task
    # runs harmlessly in dev without real mail infrastructure.
    # Production deployments set these via LODGE_SMTP_* env vars.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "noreply@lodge.local"
    smtp_starttls: bool = True
