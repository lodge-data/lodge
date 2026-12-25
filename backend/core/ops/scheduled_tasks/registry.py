"""Registry of periodic tasks the scheduler runs on a cron schedule.

Each task is a pure data tuple pairing a cron expression with a handler
callable. The scheduler (`backend/workers/scheduler.py`) iterates this
registry on every tick, checks `scheduled_task_state` for each task's
last_run, runs any that are due, and updates state.

Tasks added here MUST be:

- Idempotent (may get retried if the process dies mid-run)
- Fast-ish relative to the 60-second tick (handlers block the scheduler
  for their duration; if a task takes many minutes, dispatch it to a
  dramatiq worker from inside the handler instead of doing the work
  synchronously)
- Safe to run concurrently with other app traffic (no global locks)

The connector sync tick is NOT in this registry — it has per-row
locking semantics that don't fit the general periodic model.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from backend.config import settings
from backend.core.ops.scheduled_tasks.base import (
    LONG_RUNNING_STATEMENT_TIMEOUT_MS,
    PeriodicTask,
    resolve_cron,
)

logger = logging.getLogger(__name__)


def _build_registry() -> list[PeriodicTask]:
    """Build the task registry from the current settings snapshot.

    Called once at scheduler startup. Dynamic changes to settings
    require a scheduler restart to take effect — same pattern as
    dramatiq actors.
    """
    # Imported lazily so the registry module itself has no cycles with
    # the task handlers (which import backend.core.ops.backup etc).
    from backend.core.ops.scheduled_tasks.registry_branches import branch_tasks
    from backend.core.ops.scheduled_tasks.registry_communications import (
        communications_tasks,
    )
    from backend.core.ops.scheduled_tasks.registry_data_exports import data_export_tasks
    from backend.core.ops.scheduled_tasks.registry_llm_catalog import llm_catalog_tasks
    from backend.core.ops.scheduled_tasks.registry_metering import metering_tasks
    from backend.core.ops.scheduled_tasks.registry_modeling import modeling_tasks
    from backend.core.ops.scheduled_tasks.registry_ontology_revisions import (
        ontology_revision_tasks,
    )
    from backend.core.ops.scheduled_tasks.registry_search import search_tasks
    from backend.core.ops.scheduled_tasks.registry_self_serve import self_serve_tasks
    from backend.core.ops.tasks.compliance.audit_chain_verify import (
        run_audit_chain_verification,
    )
    from backend.core.ops.tasks.compliance.backup import run_scheduled_backup
    from backend.core.ops.tasks.compliance.backup_verify import run_backup_verification
    from backend.core.ops.tasks.compliance.dr_alerts import run_dr_alerts
    from backend.core.ops.tasks.compliance.tenant_export import (
        run_scheduled_tenant_exports,
    )
    from backend.core.ops.tasks.metering.sms_settlement import run_scheduled_sms_settlement
    from backend.core.ops.tasks.ontology.brief_scores import run_scheduled_brief_scoring
    from backend.core.ops.tasks.ontology.engineering_verification_refresh import (
        run_scheduled_engineering_verification_refresh,
    )
    from backend.core.ops.tasks.ontology.materialization_freshness import (
        run_scheduled_materialization_freshness,
    )
    from backend.core.ops.tasks.ontology.property_facet_summary_sweep import (
        run_scheduled_property_facet_summary_sweep,
    )
    from backend.core.ops.tasks.ontology.spatial_proximity import (
        run_scheduled_spatial_proximity_linking,
    )
    from backend.core.ops.tasks.ontology.text_mentions import (
        run_scheduled_text_mention_linking,
    )
    from backend.core.ops.tasks.pipelines.managed_pipeline_writebacks import (
        run_scheduled_managed_pipeline_writebacks,
    )
    from backend.core.ops.tasks.pipelines.managed_pipelines import (
        run_scheduled_managed_pipeline_dispatch,
    )
    from backend.core.ops.tasks.pipelines.quality import run_scheduled_quality_eval
    from backend.core.ops.tasks.pipelines.transforms import (
        run_scheduled_transform_dispatch,
    )
    from backend.core.ops.tasks.retention.library_trash import (
        run_scheduled_library_trash_purge,
    )
    from backend.core.ops.tasks.retention.ontology_history import (
        run_scheduled_ontology_history_purge,
    )
    from backend.core.ops.tasks.retention.policies import (
        run_scheduled_retention_policies,
    )
    from backend.core.ops.tasks.retention.purge import run_scheduled_retention_purge
    from backend.core.ops.tasks.retention.upload_sessions import (
        run_scheduled_upload_session_sweep,
    )
    from backend.core.ops.tasks.search.saved_search_alerts import (
        run_scheduled_saved_search_alerts,
    )
    from backend.core.ops.tasks.system.access_governance import run_scheduled_access_governance
    from backend.core.ops.tasks.system.agent_goal_waits import (
        run_scheduled_agent_goal_waits,
    )
    from backend.core.ops.tasks.system.asset_graph_sensors import (
        run_scheduled_asset_graph_sensors,
    )
    from backend.core.ops.tasks.system.custom_domain_recheck import (
        run_scheduled_custom_domain_recheck,
    )
    from backend.core.ops.tasks.system.entity_resolution_recovery import (
        run_scheduled_entity_resolution_recovery,
    )
    from backend.core.ops.tasks.system.health import run_scheduled_health_compute
    from backend.core.ops.tasks.system.materialization_scratch_reclamation import (
        run_scheduled_materialization_scratch_reclamation,
    )
    from backend.core.ops.tasks.system.ontology_extraction_recovery import (
        run_scheduled_ontology_extraction_recovery,
    )
    from backend.core.ops.tasks.system.ontology_summary_projections import (
        run_scheduled_ontology_summary_projection_refresh,
    )
    from backend.core.ops.tasks.system.operational_rules import (
        run_scheduled_operational_rules,
    )
    from backend.core.ops.tasks.system.project_tenant_move_cancellation import (
        run_scheduled_project_tenant_move_cancellation,
    )
    from backend.core.ops.tasks.system.projection_run_reconciliation import (
        run_scheduled_projection_run_reconciliation,
    )
    from backend.core.ops.tasks.system.public_app_read_warm import (
        run_scheduled_public_app_read_warm,
    )
    from backend.core.ops.tasks.system.read_cache_log_compaction import (
        run_scheduled_read_cache_log_compaction,
    )
    from backend.core.ops.tasks.system.read_cache_refresh import (
        run_scheduled_read_cache_refresh,
    )
    from backend.core.ops.tasks.system.synthetic_probes import (
        run_scheduled_synthetic_probes,
    )
    from backend.core.ops.tasks.system.tabular_mapping_purge_cancellation import (
        run_scheduled_mapping_purge_cancellation,
    )

    return [
        # Keep bounded storage reclamation ahead of long serial maintenance
        # such as backups and project-wide health computation. A slow task
        # later in this registry may delay the next scheduler tick, but must
        # not strand already-drained scratch storage ahead of it.
        PeriodicTask(
            name="materialization_scratch_reclamation_1m",
            description=(
                "Reclaim bounded pages of transient scratch rows left by terminal "
                "tabular materializations when their worker-side cleanup was interrupted, "
                "then return physical storage when every scratch table is empty"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_materialization_scratch_reclamation,
        ),
        PeriodicTask(
            # The name predates the weekly cadence and stays as the state key.
            name="backup_daily",
            description="Run the weekly pg_dump into the configured snapshot backup store",
            cron=resolve_cron("0 3 * * 0", settings.scheduled_backup_cron),
            handler=run_scheduled_backup,
            enabled=settings.scheduled_backup_enabled,
            # pg_dump is bounded by backup_timeout_seconds and can legitimately
            # run close to it on a large database. Give the SLO "stuck handler"
            # wedge 15 minutes of margin past the timeout so the admin UI
            # doesn't flag the nightly backup as stale while it's legally
            # running; the worker's time limit is the same window.
            running_timeout=timedelta(seconds=settings.backup_timeout_seconds)
            + timedelta(minutes=15),
            # The dump streams tens of GB and runs for over an hour. Inline it
            # held the scheduler tick for the whole dump every night.
            runs_on_worker=True,
        ),
        PeriodicTask(
            name="backup_verify_daily",
            description=(
                "Probe recent backup files with pg_restore --list to confirm "
                "they are intact and can be restored"
            ),
            cron=resolve_cron("0 5 * * *", settings.scheduled_backup_verify_cron),
            handler=run_backup_verification,
            enabled=settings.scheduled_backup_verify_enabled,
        ),
        PeriodicTask(
            name="upload_session_sweep_15m",
            description=(
                "Release object-storage parts staged by chunked uploads that "
                "expired unfinished or whose inline cleanup did not complete"
            ),
            cron="*/15 * * * *",
            handler=run_scheduled_upload_session_sweep,
        ),
        PeriodicTask(
            name="library_trash_purge_hourly",
            description=(
                "Permanently remove Library items that have stayed in the trash for "
                "more than 30 days"
            ),
            cron="17 * * * *",
            handler=run_scheduled_library_trash_purge,
        ),
        PeriodicTask(
            name="retention_purge_daily",
            description=("Hard-delete soft-deleted documents older than the retention window"),
            cron=resolve_cron("0 4 * * *", settings.scheduled_retention_cron),
            handler=run_scheduled_retention_purge,
            # Unbatched DELETEs of every expired document, chunk and telemetry
            # row: a first run after a long gap is one big statement.
            statement_timeout_ms=LONG_RUNNING_STATEMENT_TIMEOUT_MS,
            enabled=settings.scheduled_retention_enabled,
        ),
        PeriodicTask(
            name="ontology_history_purge_daily",
            description=(
                "Hard-delete aged ontology history: terminal/stuck projection "
                "runs (newest run per asset always survives), domain events, "
                "resolved raw observations, orphaned asset-graph executions, "
                "and terminal extraction batches past their retention windows"
            ),
            cron=resolve_cron("45 4 * * *", settings.scheduled_ontology_history_purge_cron),
            handler=run_scheduled_ontology_history_purge,
            # Projection runs delete in committed batches. domain_events is
            # still one DELETE, so keep the long bound.
            statement_timeout_ms=LONG_RUNNING_STATEMENT_TIMEOUT_MS,
            enabled=settings.scheduled_ontology_history_purge_enabled,
        ),
        PeriodicTask(
            name="dr_alerts_dispatch",
            description=(
                "Walk DR alert rules (stale backup, archiver failure, "
                "replication, drill failure) and dispatch alerts via "
                "the existing alerting service"
            ),
            cron=resolve_cron("*/15 * * * *", settings.scheduled_dr_alerts_cron),
            handler=run_dr_alerts,
            enabled=settings.scheduled_dr_alerts_enabled,
        ),
        PeriodicTask(
            name="synthetic_probes_dispatch",
            description=(
                "Run every registered synthetic probe (DB connectivity, "
                "object storage health, realtime reachability — operators "
                "register more) and dispatch alerts on failure"
            ),
            cron=resolve_cron("*/5 * * * *", settings.scheduled_synthetic_probes_cron),
            handler=run_scheduled_synthetic_probes,
            enabled=settings.scheduled_synthetic_probes_enabled,
        ),
        PeriodicTask(
            name="audit_chain_verify",
            description=(
                "Walk the audit log and confirm every row's prev_hash + "
                "row_hash. Fans tamper / truncation findings into the "
                "alerting service at severity=critical."
            ),
            cron=resolve_cron("0 * * * *", settings.scheduled_audit_chain_verify_cron),
            handler=run_audit_chain_verification,
            enabled=settings.scheduled_audit_chain_verify_enabled,
        ),
        PeriodicTask(
            name="tenant_exports_dispatch",
            description=(
                "Walk per-tenant export schedules and fire any whose cron is "
                "due, then apply each tenant's retention window"
            ),
            cron=resolve_cron("*/15 * * * *", settings.scheduled_tenant_exports_cron),
            handler=run_scheduled_tenant_exports,
            # Dumps a whole tenant's tables inline; one table scan can run
            # for many minutes.
            statement_timeout_ms=LONG_RUNNING_STATEMENT_TIMEOUT_MS,
            enabled=settings.scheduled_tenant_exports_enabled,
        ),
        *llm_catalog_tasks(),
        PeriodicTask(
            name="health_compute_6h",
            description=(
                "Compute per-asset health metrics (size, upstream/downstream "
                "edge counts, lineage status) across every project"
            ),
            cron=resolve_cron("0 */6 * * *", settings.scheduled_health_compute_cron),
            handler=run_scheduled_health_compute,
            enabled=settings.scheduled_health_compute_enabled,
        ),
        PeriodicTask(
            name="quality_eval_3h",
            description=("Iterate enabled data_quality_rules and persist run outcomes"),
            cron=resolve_cron("30 */3 * * *", settings.scheduled_quality_eval_cron),
            handler=run_scheduled_quality_eval,
            enabled=settings.scheduled_quality_eval_enabled,
        ),
        PeriodicTask(
            name="transform_dispatch_5m",
            description=(
                "Dispatch transforms whose schedule_cron is due OR whose "
                "declared inputs materialized after their last run"
            ),
            cron=resolve_cron("*/5 * * * *", settings.scheduled_transform_dispatch_cron),
            handler=run_scheduled_transform_dispatch,
            enabled=settings.scheduled_transform_dispatch_enabled,
        ),
        PeriodicTask(
            name="managed_pipeline_dispatch_1m",
            description=(
                "Advance active managed-pipeline runs and dispatch due "
                "interval/cron triggers for governed connector and transform DAGs"
            ),
            cron=resolve_cron(
                "*/1 * * * *",
                settings.scheduled_managed_pipeline_dispatch_cron,
            ),
            handler=run_scheduled_managed_pipeline_dispatch,
            enabled=settings.scheduled_managed_pipeline_dispatch_enabled,
        ),
        PeriodicTask(
            name="managed_pipeline_writebacks_1m",
            description=(
                "Dispatch approved managed-pipeline outbound writebacks "
                "with the same durable retry posture as webhook delivery"
            ),
            cron=resolve_cron(
                "*/1 * * * *",
                settings.scheduled_managed_pipeline_dispatch_cron,
            ),
            handler=run_scheduled_managed_pipeline_writebacks,
            enabled=settings.scheduled_managed_pipeline_dispatch_enabled,
        ),
        PeriodicTask(
            name="sms_price_settlement_5m",
            description=(
                "Settle Lodge-funded SMS reservations to the price Twilio reports, "
                "so included amounts and invoices carry actual cost"
            ),
            cron="*/5 * * * *",
            handler=run_scheduled_sms_settlement,
            enabled=True,
            # Each settlement is a Twilio request; never hold the scheduler tick.
            runs_on_worker=True,
        ),
        PeriodicTask(
            name="operational_rules_2m",
            description=(
                "Wake operational rules: events since the durable watermark, "
                "objects dwelling past a threshold, and schedules whose "
                "bucket is due"
            ),
            cron=resolve_cron(
                "*/2 * * * *",
                settings.scheduled_operational_rules_cron,
            ),
            handler=run_scheduled_operational_rules,
            enabled=settings.scheduled_operational_rules_enabled,
        ),
        PeriodicTask(
            name="engineering_verification_refresh_5m",
            description=(
                "Recheck governed engineering verification bases and emit one "
                "review event for each changed invalidation fingerprint"
            ),
            cron=resolve_cron(
                "*/5 * * * *",
                settings.scheduled_engineering_verification_refresh_cron,
            ),
            handler=run_scheduled_engineering_verification_refresh,
            enabled=settings.scheduled_engineering_verification_refresh_enabled,
        ),
        *communications_tasks(settings),
        *search_tasks(settings),
        *ontology_revision_tasks(),
        PeriodicTask(
            name="custom_domain_recheck_daily",
            description=(
                "Re-check every verified tenant custom domain's _lodge-verify TXT record; "
                "two consecutive definitive misses unverify the domain"
            ),
            cron=resolve_cron("17 4 * * *", settings.scheduled_custom_domain_recheck_cron),
            handler=run_scheduled_custom_domain_recheck,
            enabled=settings.scheduled_custom_domain_recheck_enabled,
        ),
        *data_export_tasks(),
        *metering_tasks(),
        *modeling_tasks(),
        *self_serve_tasks(settings),
        PeriodicTask(
            name="text_mention_linking_5m",
            description=(
                "Link source entities to the target entities their text names, for "
                "every enabled text_mention relationship type; one bounded, "
                "idempotent pass per project over the lookback window"
            ),
            cron=resolve_cron("*/5 * * * *", settings.scheduled_text_mention_linking_cron),
            handler=run_scheduled_text_mention_linking,
            enabled=settings.scheduled_text_mention_linking_enabled,
        ),
        PeriodicTask(
            name="spatial_proximity_linking_5m",
            description=(
                "Link source entities to the target entities within their radius, for "
                "every enabled spatial_proximity relationship type; one bounded, "
                "idempotent pass per project over the lookback window"
            ),
            cron=resolve_cron("*/5 * * * *", settings.scheduled_spatial_proximity_linking_cron),
            handler=run_scheduled_spatial_proximity_linking,
            enabled=settings.scheduled_spatial_proximity_linking_enabled,
        ),
        PeriodicTask(
            name="brief_scoring_1h",
            description=(
                "Append each briefed entity's named-parts score as a brief_score "
                "observation (one per entity per hour bucket) for every type whose "
                "summary card declares a brief"
            ),
            cron=resolve_cron("20 * * * *", settings.scheduled_brief_scoring_cron),
            handler=run_scheduled_brief_scoring,
            enabled=settings.scheduled_brief_scoring_enabled,
        ),
        PeriodicTask(
            name="materialization_freshness_15m",
            description=(
                "Queue a durable materialization run for every active tabular mapping "
                "whose DataTable has a transaction newer than its last run, per project, "
                "in dependency order, a bounded slice per tick"
            ),
            cron=resolve_cron(
                "7,22,37,52 * * * *", settings.scheduled_materialization_freshness_cron
            ),
            handler=run_scheduled_materialization_freshness,
            enabled=settings.scheduled_materialization_freshness_enabled,
        ),
        PeriodicTask(
            name="property_facet_summary_sweep_3h",
            description=(
                "Dispatch a refresh for every project with a dirty property-facet "
                "cache row: the backstop when a write-path dispatch was lost or a "
                "refresh was interrupted before it finished"
            ),
            cron=resolve_cron("10 */3 * * *", settings.scheduled_property_facet_summary_cron),
            handler=run_scheduled_property_facet_summary_sweep,
            enabled=settings.scheduled_property_facet_summary_enabled,
        ),
        PeriodicTask(
            name="retention_policies_6h",
            description=(
                "Apply every enabled RetentionPolicy: set "
                "archived_at on rows of the declared asset_kind "
                "whose updated_at is older than archive_after_days"
            ),
            cron=resolve_cron(
                "15 */6 * * *",
                settings.scheduled_retention_policies_cron,
            ),
            handler=run_scheduled_retention_policies,
            enabled=settings.scheduled_retention_policies_enabled,
        ),
        PeriodicTask(
            name="saved_search_alerts_5m",
            description=(
                "Replay each alert_enabled saved search via OpenSearch, "
                "diff hits against last_seen_asset_ids snapshot, fire "
                "in_app notifications + DomainEvents on new matches"
            ),
            cron=resolve_cron(
                "*/5 * * * *",
                settings.scheduled_saved_search_alerts_cron,
            ),
            handler=run_scheduled_saved_search_alerts,
            enabled=settings.scheduled_saved_search_alerts_enabled,
        ),
        PeriodicTask(
            name="ontology_extraction_recovery_1m",
            description=(
                "Redispatch queued extraction batches whose message was lost and "
                "running batches whose heartbeat expired"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_ontology_extraction_recovery,
        ),
        PeriodicTask(
            name="ontology_summary_projection_refresh_1m",
            description=(
                "Queue a bounded, revision-aware refresh pass for app-declared "
                "ontology summary projections"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_ontology_summary_projection_refresh,
        ),
        PeriodicTask(
            name="ontology_read_cache_maintenance_1m",
            description=(
                "Compact the read-cache change log and reconcile the response "
                "cache's Redis byte counter with what is actually stored"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_read_cache_log_compaction,
        ),
        PeriodicTask(
            name="ontology_read_cache_refresh_1m",
            description=(
                "Queue a low-priority recomputation of recently used read-cache "
                "entries whose project data changed, so visitors keep hitting"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_read_cache_refresh,
        ),
        PeriodicTask(
            name="public_app_read_warm_1m",
            description=(
                "Queue a low-priority recomputation of hosted apps' recently used "
                "reads, per viewer, whose inputs changed or whose app was republished"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_public_app_read_warm,
        ),
        PeriodicTask(
            name="entity_resolution_recovery_1m",
            description=(
                "Recover identity-resolution jobs whose renewable worker lease "
                "expired, including abandoned cancellation requests, request a "
                "run for each type whose contract or FS revision changed since "
                "its latest run, and start pending runs whose entity type has no "
                "active run"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_entity_resolution_recovery,
        ),
        PeriodicTask(
            name="agent_goal_waits_1m",
            description=(
                "Wake agent goals parked on background work: match recent "
                "terminal domain events against what each waiting goal awaits, "
                "and resume any goal whose wait deadline passed so a lost event "
                "cannot strand it"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_agent_goal_waits,
        ),
        PeriodicTask(
            name="projection_run_reconciliation_15m",
            description=(
                "Close projection runs whose backing tabular materialization "
                "attempt died without stamping them terminal (killed worker, "
                "cancel, superseded retry) so the Runs UI cannot show rows "
                "spinning forever"
            ),
            cron="*/15 * * * *",
            handler=run_scheduled_projection_run_reconciliation,
        ),
        PeriodicTask(
            name="access_governance_1m",
            description=(
                "Apply queued access rule, record and grant changes. Workers are "
                "asked to drain right away; this picks up anything they missed so a "
                "new record or person is never left unclassified"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_access_governance,
        ),
        *branch_tasks(),
        PeriodicTask(
            name="mapping_purge_cancellation_1m",
            description=(
                "End mapping purges an operator cancelled and whose worker then "
                "died. The run dispatch sweep deliberately refuses to re-dispatch a "
                "cancelled destructive run, so nothing else releases the "
                "mapping's single-flight slot or unblocks a branch merge behind it"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_mapping_purge_cancellation,
        ),
        PeriodicTask(
            name="project_tenant_move_cancellation_1m",
            description=(
                "End project tenant moves an operator cancelled and whose worker "
                "then died. The run dispatch sweep deliberately refuses to re-dispatch a "
                "cancelled move, so nothing else releases the project's "
                "single-flight slot and the project stays unmovable behind it"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_project_tenant_move_cancellation,
        ),
        PeriodicTask(
            name="asset_graph_sensors_2m",
            description=(
                "Bridge from DomainEvent stream to asset-graph "
                "runtime — match recent verbs against registered "
                "@sensors and dispatch the triggered assets via "
                "run_plan(). No-ops cheaply when no @assets are "
                "registered, so safe to leave enabled while the "
                "pipelines migrate one-by-one."
            ),
            cron=resolve_cron(
                "*/2 * * * *",
                settings.scheduled_asset_graph_sensors_cron,
            ),
            handler=run_scheduled_asset_graph_sensors,
            # Runs asset materializations (projection rebuilds) inline; the
            # default bound would dead-letter legitimate rebuilds.
            statement_timeout_ms=LONG_RUNNING_STATEMENT_TIMEOUT_MS,
            # A triggered network graph projection can rebuild for many
            # minutes; inside the tick it would hold every task behind it. On the
            # worker it holds one thread. Its graph statements are capped at
            # four minutes each, so the time limit lands between statements.
            runs_on_worker=True,
            running_timeout=timedelta(hours=1),
            enabled=settings.scheduled_asset_graph_sensors_enabled,
        ),
    ]


# Exposed as a function rather than a module-level list so tests can
# rebuild the registry with monkeypatched settings.
def get_registry() -> list[PeriodicTask]:
    return _build_registry()
