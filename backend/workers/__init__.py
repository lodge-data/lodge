"""
Dramatiq worker configuration.

This module is the entry point for the dramatiq CLI:
    python -m dramatiq backend.workers

It configures the Redis broker and imports all actor modules so dramatiq
can discover the registered tasks.
"""

import importlib
import logging
import os
import sys
import uuid

import dramatiq
import redis
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import Retries, ShutdownNotifications, default_middleware
from dramatiq.middleware import prometheus as dramatiq_prometheus

from backend.config import settings
from backend.core.db.session import set_control_session_factory, set_session_factory
from backend.core.middleware.principal_context import clear_access_principal
from backend.core.middleware.tenant_context import (
    clear_tenant_context,
    get_tenant_id,
    set_current_tenant_id,
)
from backend.core.observability.logging import compact_dramatiq_skip_logs, quiet_noisy_sdk_loggers
from backend.core.ontology.branch_scope import current_project_branch_id, pin_project_branch
from backend.core.project_branches.runtime import parse_project_branch_argument
from backend.models.registry import register_models
from backend.modules.analytics import configure_analytics
from backend.modules.analytics.middleware import AnalyticsWorkerMiddleware
from backend.worker_metrics import ExplicitWorkerPrometheus, configure_worker_prometheus
from backend.workers.access_context import (
    WorkerAccessMiddleware,
    clear_worker_access,
    reject_access_message,
)
from backend.workers.capacity import (
    validate_worker_cli_concurrency,
    validate_worker_connection_budget,
)
from backend.workers.fair_admission import FairShareMiddleware, WorkPriorityMiddleware
from backend.workers.pipeline_offers import PipelineOfferMiddleware
from backend.workers.pipeline_run_attribution import PipelineRunAttributionMiddleware
from backend.workers.process_lifecycle import WorkerProcessLifecycleMiddleware
from backend.workers.queue_recovery import QueueRecoveryMiddleware
from backend.workers.resource_metering import ResourceMeteringMiddleware
from backend.workers.rollout_admission import RolloutAdmissionMiddleware
from backend.workers.runtime import get_control_session as get_worker_control_session
from backend.workers.runtime import get_session as get_worker_session
from backend.workers.shutdown_markers import ChatHandoverMiddleware, ShutdownMarkersMiddleware


class TenantContextMiddleware(dramatiq.Middleware):
    """Carry authenticated tenant scope across the queue boundary.

    Worker threads are long-lived and process messages for different
    tenants in the same context. Enqueue stamps the current tenant onto the
    broker message, processing restores it, and every exit path clears it.
    This is the worker-side mirror of the HTTP tenant middleware.
    """

    option_name = "tenant_id"

    def before_enqueue(self, broker, message, delay):  # type: ignore[no-untyped-def]
        if self.option_name not in message.options:
            current = get_tenant_id()
            message.options[self.option_name] = str(current) if current is not None else None

    def before_process_message(self, broker, message):  # type: ignore[no-untyped-def]
        clear_tenant_context()
        clear_worker_access()
        raw = message.options.get(self.option_name)
        if raw is None:
            return
        try:
            tenant_id = uuid.UUID(str(raw))
        except (TypeError, ValueError):
            reject_access_message(message, "worker message tenant_id must be a UUID")
        set_current_tenant_id(tenant_id)

    def after_process_message(self, broker, message, *, result=None, exception=None):  # type: ignore[no-untyped-def]
        clear_tenant_context()
        clear_access_principal()

    def after_skip_message(self, broker, message):  # type: ignore[no-untyped-def]
        clear_tenant_context()
        clear_access_principal()


class ProjectBranchContextMiddleware(dramatiq.Middleware):
    """Persist and restore the selected project branch for every queue message.

    Request contextvars do not cross the Redis queue boundary. Stamping the
    branch in broker middleware makes that boundary exhaustive: every actor,
    including actors added later, inherits the enqueueing branch without each
    call site having to remember custom arguments. Recovery sweeps may still
    pass an explicit branch argument when they intentionally dispatch from
    Main into a branch.
    """

    option_name = "project_branch_id"
    # Set only by this middleware, together with the stamp. A delayed message
    # (a Retries backoff, a metering deferral, any ``delay=``) is parked on a
    # delay queue and, once its eta passes, re-enqueued by Dramatiq's consumer
    # thread, which has no ambient branch. Without a way to tell that
    # promotion from a fresh Main enqueue, the stamp was rewritten to Main
    # and a branch-owned job ran, or failed, against the wrong scope.
    stamped_option_name = "project_branch_stamped"

    def before_enqueue(self, broker, message, delay):  # type: ignore[no-untyped-def]
        ambient = current_project_branch_id()
        if ambient is None and message.options.get(self.stamped_option_name) is True:
            # Promotion of a message this middleware already stamped. The
            # ambient scope always wins when one is selected, and a
            # caller-supplied ``project_branch_id`` without this marker is
            # still rewritten, so enqueue cannot route into a branch.
            return
        message.options[self.option_name] = str(ambient) if ambient is not None else None
        message.options[self.stamped_option_name] = True

    def before_process_message(self, broker, message):  # type: ignore[no-untyped-def]
        # Fail closed even if a malformed message follows an interrupted actor
        # whose normal after-hook never ran in this worker thread.
        pin_project_branch(None)
        pin_project_branch(parse_project_branch_argument(message.options.get(self.option_name)))

    def after_process_message(self, broker, message, *, result=None, exception=None):  # type: ignore[no-untyped-def]
        pin_project_branch(None)

    def after_skip_message(self, broker, message):  # type: ignore[no-untyped-def]
        pin_project_branch(None)


def _propagate_runtime_paths_to_spawned_children() -> None:
    """Keep macOS spawned worker children on the parent's dependency path.

    ``uv run --with-requirements`` exposes its ephemeral dependency environment
    through ``sys.path``. Dramatiq worker child processes are spawned with the
    platform Python executable on macOS, so they can lose those paths unless
    they are also present in ``PYTHONPATH``.
    """

    existing = [path for path in os.environ.get("PYTHONPATH", "").split(os.pathsep) if path]
    existing_set = set(existing)
    dependency_paths = [
        path
        for path in sys.path
        if path
        and path not in existing_set
        and (path.endswith("site-packages") or path.endswith("dist-packages"))
    ]
    if dependency_paths:
        os.environ["PYTHONPATH"] = os.pathsep.join([*dependency_paths, *existing])


_propagate_runtime_paths_to_spawned_children()

configure_worker_prometheus(dramatiq_prometheus)
quiet_noisy_sdk_loggers()
compact_dramatiq_skip_logs()

# The plan gates read per-process settings, so a worker missing
# LODGE_DEPLOYMENT_PLAN silently serves the Enterprise surface set.
# Log the resolved plan so env drift between services is visible.
logging.getLogger("lodge").info("Worker deployment plan: %s", settings.deployment_plan)
validate_worker_cli_concurrency(settings, sys.argv)
_connection_capacity = validate_worker_connection_budget(settings)
logging.getLogger("lodge").info(
    "Worker database connection capacity: %s (budget=%d)",
    _connection_capacity.summary(),
    settings.worker_database_connection_budget,
)

# Azure's outbound path silently drops TCP connections that go quiet (LB
# idle timeout ~4 min). A materialization's long DB-bound drain is exactly
# such a quiet stretch: when its Redis connections drop, the dramatiq
# master exits and the restart kills the run. Keepalives stop the drops; the health check
# revalidates a socket before use so a dropped one reconnects instead of crashing the consumer
# thread. The pool must be built explicitly: RedisBroker(url=...) derives its pool from the URL
# alone and silently discards per-connection kwargs.
_broker_redis_pool = redis.ConnectionPool.from_url(
    settings.redis_url,
    socket_keepalive=True,
    health_check_interval=30,
    retry_on_timeout=True,
)
explicit_metrics = "backend.worker_metrics:serve_worker_metrics" in sys.argv
middleware = [
    ExplicitWorkerPrometheus()
    if explicit_metrics and cls is dramatiq_prometheus.Prometheus
    else cls()
    for cls in default_middleware
]
broker = RedisBroker(
    middleware=middleware,
    client=redis.StrictRedis(connection_pool=_broker_redis_pool),
    namespace=settings.worker_broker_namespace,
)
broker.add_middleware(WorkerProcessLifecycleMiddleware())
broker.add_middleware(TenantContextMiddleware())
broker.add_middleware(WorkerAccessMiddleware())
broker.add_middleware(WorkPriorityMiddleware())
# Ahead of fair turns and metering: a delivery they defer has already renewed
# its pipeline-run offer, so the scheduler does not offer the run again.
broker.add_middleware(PipelineOfferMiddleware())
# Ahead of metering: a delivery refused for its fair turn is re-offered, never
# admitted or charged.
broker.add_middleware(FairShareMiddleware())
broker.add_middleware(QueueRecoveryMiddleware())
# Ahead of metering: the attempt's admission records the pipeline run it works for.
broker.add_middleware(PipelineRunAttributionMiddleware())
broker.add_middleware(ResourceMeteringMiddleware())
# Ahead of ShutdownNotifications: the markers are written before any
# interrupted actor hands its run back and clears its own.
broker.add_middleware(ShutdownMarkersMiddleware(), before=ShutdownNotifications)
broker.add_middleware(ChatHandoverMiddleware(), before=ShutdownNotifications)
# ``after_*`` hooks run in reverse order. Installing before Retries keeps the
# branch active while Dramatiq re-enqueues a failed message, then clears it.
broker.add_middleware(ProjectBranchContextMiddleware(), before=Retries)
# Before Retries for the same reason: its after hook then sees the attempt
# count Retries recorded and whether the message is out of retries.
broker.add_middleware(AnalyticsWorkerMiddleware(), before=Retries)
if settings.worker_rollout_fence:
    broker.add_middleware(
        RolloutAdmissionMiddleware(fence=settings.worker_rollout_fence),
        before=Retries,
    )
dramatiq.set_broker(broker)

# Side-effect imports: models register on SQLModel.metadata, actor modules
# register their tasks with the dramatiq broker.
register_models()
set_session_factory(get_worker_session)
set_control_session_factory(get_worker_control_session)
configure_analytics()
for _module_name in (
    "backend.workers.access_aggregates",
    "backend.workers.agent_goals",
    "backend.workers.agent_tasks",
    "backend.workers.app_build",
    "backend.workers.audit.streaming",
    "backend.workers.asset_graph",
    "backend.workers.operations.dr_drills",
    "backend.workers.operations.project_artifact_recoveries",
    "backend.workers.operations.project_deletions",
    "backend.workers.operations.datatable_restores",
    "backend.workers.documents.workspace_reextract",
    "backend.workers.documents.file_promotion",
    "backend.workers.documents.file_upload",
    "backend.workers.effective_memberships",
    "backend.workers.entity_embedding_reconcile",
    "backend.workers.access_governance",
    "backend.workers.entity_resolution",
    "backend.workers.entity_source_extraction",
    "backend.workers.geo_elevation",
    "backend.workers.geo_space_time_search",
    "backend.workers.site_models",
    "backend.workers.ingest",
    "backend.workers.library_transfers",
    "backend.workers.main_compaction",
    "backend.workers.managed_pipelines",
    "backend.workers.function_previews",
    "backend.workers.model_bundle_jobs",
    "backend.workers.model_deployment_costs",
    "backend.workers.model_deployments",
    "backend.workers.model_inference_recovery",
    "backend.workers.model_qualifications",
    "backend.workers.model_run_costs",
    "backend.workers.modeling",
    "backend.workers.ontology_operations",
    "backend.workers.ontology_summary",
    "backend.workers.summary_integrity",
    "backend.workers.profile_summaries",
    "backend.workers.property_facet_summary",
    "backend.workers.property_merge_proposals",
    "backend.workers.read_cache_refresh",
    "backend.workers.public_app_read_warm",
    "backend.workers.ontology_extraction",
    "backend.workers.project_branch_readiness",
    "backend.workers.project_branches",
    "backend.workers.project_tenant_reassignment",
    "backend.workers.schedules.tasks",
    "backend.workers.tabular_materialization",
    "backend.workers.tabular_property_index",
    "backend.workers.tabular_mapping_purge",
    "backend.workers.tenant_data_exports",
    "backend.workers.video_storyboards",
):
    importlib.import_module(_module_name)
